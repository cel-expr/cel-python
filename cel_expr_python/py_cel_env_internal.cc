// Copyright 2025 Google LLC
//
// Licensed under the Apache License, Version 2.0 (the "License");
// you may not use this file except in compliance with the License.
// You may obtain a copy of the License at
//
//     https://www.apache.org/licenses/LICENSE-2.0
//
// Unless required by applicable law or agreed to in writing, software
// distributed under the License is distributed on an "AS IS" BASIS,
// WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
// See the License for the specific language governing permissions and
// limitations under the License.

#include "cel_expr_python/py_cel_env_internal.h"

#include <memory>
#include <string>
#include <unordered_map>
#include <utility>
#include <vector>

#include "absl/base/call_once.h"
#include "absl/container/flat_hash_map.h"
#include "absl/log/absl_check.h"
#include "absl/status/status.h"
#include "absl/status/statusor.h"
#include "absl/strings/str_cat.h"
#include "checker/type_checker_builder.h"
#include "common/container.h"
#include "common/function_descriptor.h"
#include "common/kind.h"
#include "common/type.h"
#include "compiler/compiler.h"
#include "env/config.h"
#include "env/env.h"
#include "env/env_runtime.h"
#include "env/env_std_extensions.h"
#include "env/runtime_std_extensions.h"
#include "env/type_info.h"
#include "runtime/reference_resolver.h"
#include "runtime/runtime.h"
#include "runtime/runtime_builder.h"
#include "runtime/runtime_options.h"
#include "cel_expr_python/cel_extension.h"
#include "cel_expr_python/py_cel_env_config.h"
#include "cel_expr_python/py_cel_function.h"
#include "cel_expr_python/py_cel_function_decl.h"
#include "cel_expr_python/py_cel_options.h"
#include "cel_expr_python/py_cel_overload.h"
#include "cel_expr_python/py_cel_python_extension.h"
#include "cel_expr_python/py_cel_type.h"
#include "cel_expr_python/py_descriptor_database.h"
#include "cel_expr_python/py_error_status.h"
#include "cel_expr_python/py_message_factory.h"
#include "cel_expr_python/status_macros.h"
#include "google/protobuf/arena.h"
#include "google/protobuf/descriptor.h"
#include <pybind11/pybind11.h>

namespace cel_python {

namespace {

static const cel::FunctionDescriptorOptions kFunctionDescriptorOptions = {
    .is_strict = true, .is_contextual = true};

}  // namespace

PyCelEnvInternal::PyCelEnvInternal(
    const PyCelEnvConfig& env_config, const PyCelOptions& options,
    PyObject* py_descriptor_pool,
    std::vector<CelExtensionHandle> extension_handles,
    absl::flat_hash_map<std::string, py::object>& function_impls)
    : env_config_(env_config),
      options_(options),
      py_descriptor_database_(py_descriptor_pool),
      descriptor_pool_(
          std::make_shared<google::protobuf::DescriptorPool>(&py_descriptor_database_)),
      message_factory_(descriptor_pool_.get()),
      py_message_factory_(
          std::make_shared<PyMessageFactory>(py_descriptor_pool)),
      extensions_(std::move(extension_handles)),
      function_impls_(std::move(function_impls)) {
  cel_env_.GetCompilerOptions().parser_options.enable_pratt_parser =
      options.enable_pratt_parser;
  // TODO(b/590210191): Enable opaque type validation once cel-python exposes
  // type declarations in cel.NewEnv.
  cel_env_.GetCompilerOptions().checker_options.enable_opaque_type_validation =
      false;

  cel_env_.SetDescriptorPool(descriptor_pool_);
  cel_env_.SetConfig(env_config_.GetConfig());
  cel::RegisterStandardExtensions(cel_env_);

  cel_env_runtime_.SetDescriptorPool(descriptor_pool_);
  cel_env_runtime_.SetConfig(env_config_.GetConfig());
  cel::RegisterStandardExtensions(cel_env_runtime_);

  for (CelExtensionHandle& extension_handle : extensions_) {
    // This should never fail because we have already called GetExtension() once
    // before calling this constructor.
    CelExtension* extension = ThrowIfError(extension_handle.GetExtension());
    cel_env_.RegisterCompilerLibrary(
        extension->name(), extension->name(), 0,
        [extension]() { return extension->GetCompilerLibrary(); });
    cel_env_runtime_.RegisterExtensionFunctions(
        extension->name(), extension->name(), 0,
        [extension](
            cel::RuntimeBuilder& runtime_builder,
            const cel::RuntimeOptions& runtime_options) -> absl::Status {
          return extension->ConfigureRuntime(runtime_builder, runtime_options);
        });
  }

  // PyCelType::FromCelType performs a deep copy and does not keep a
  // reference to any of the arena backed cel::Type instances, so it is safe to
  // use a local arena.
  google::protobuf::Arena arena;
  for (const cel::Config::VariableConfig& variable_config :
       env_config_.GetConfig().GetVariableConfigs()) {
    absl::StatusOr<cel::Type> type;
    {
      // Release the GIL during TypeInfoToType lookups to prevent lock order
      // inversion with DescriptorPool's internal mutex.
      py::gil_scoped_release gil_release;
      type = cel::TypeInfoToType(variable_config.type_info,
                                 descriptor_pool_.get(), &arena);
    }
    if (type.ok()) {
      variable_types_[variable_config.name] = PyCelType::FromCelType(*type);
    }
  }
}

PyCelEnvInternal::~PyCelEnvInternal() = default;

absl::StatusOr<std::shared_ptr<PyCelEnvInternal>>
PyCelEnvInternal::NewCelEnvInternal(
    const PyCelEnvConfig& env_config, const PyCelOptions& options,
    PyObject* py_descriptor_pool,
    const std::unordered_map<std::string, PyCelType>& variable_types,
    const std::vector<PyObject*>& extensions,
    const cel::ExpressionContainer& container,
    const std::vector<std::shared_ptr<PyCelFunctionDecl>>& functions,
    const std::unordered_map<std::string, py::object>& function_impls) {
  cel::Config config = env_config.GetConfig();

  for (const auto& [name, type] : variable_types) {
    CEL_PYTHON_RETURN_IF_ERROR(
        config.AddVariableConfig(cel::Config::VariableConfig{
            .name = name,
            .type_info = PyCelType::ToTypeInfo(type),
        }));
  }

  std::vector<CelExtensionHandle> extension_handles;
  extension_handles.reserve(extensions.size());
  for (PyObject* ext : extensions) {
    CelExtensionHandle handle(ext);
    CEL_PYTHON_ASSIGN_OR_RETURN(CelExtension * extension,
                                handle.GetExtension());

    std::string name;
    if (!extension->alias().empty() &&
        extension->alias() != extension->name()) {
      // If the configuration lists the extension by name, use the name;
      // otherwise, use the alias. This allows us to detect conflicting
      // extension registrations, whether they are included by the extension
      // name or alias.
      name = extension->alias();
      for (const cel::Config::ExtensionConfig& extension_config :
           config.GetExtensionConfigs()) {
        if (extension_config.name == extension->name()) {
          name = extension_config.name;
          break;
        }
      }
    } else {
      name = extension->name();
    }
    CEL_PYTHON_RETURN_IF_ERROR(config.AddExtensionConfig(
        name, extension->version() >= 0
                  ? extension->version()
                  : cel::Config::ExtensionConfig::kLatest));
    extension_handles.push_back(std::move(handle));
  }

  cel::Config::ContainerConfig container_config = config.GetContainerConfig();
  if (!container.container().empty()) {
    container_config.name = std::string(container.container());
  }
  for (const auto& abbr : container.ListAbbreviations()) {
    bool found = false;
    for (const auto& existing : container_config.abbreviations) {
      if (existing == abbr) {
        found = true;
        break;
      }
    }
    if (!found) {
      container_config.abbreviations.push_back(abbr);
    }
  }
  for (const auto& alias_listing : container.ListAliases()) {
    if (alias_listing.IsAbbreviation()) {
      continue;
    }
    bool found = false;
    for (const auto& existing : container_config.aliases) {
      if (existing.alias == alias_listing.alias) {
        if (existing.qualified_name != alias_listing.name) {
          return absl::InvalidArgumentError(absl::StrCat(
              "Alias '", alias_listing.alias,
              "' is already defined with a different qualified name: ",
              existing.qualified_name));
        }
        found = true;
        break;
      }
    }
    if (!found) {
      container_config.aliases.push_back(
          {.alias = alias_listing.alias, .qualified_name = alias_listing.name});
    }
  }
  config.SetContainerConfig(container_config);

  absl::flat_hash_map<std::string, py::object> impls;
  for (const std::shared_ptr<PyCelFunctionDecl>& function : functions) {
    CEL_PYTHON_RETURN_IF_ERROR(
        config.AddFunctionConfig(function->ToFunctionConfig()));

    for (const PyCelOverload& overload : function->overloads()) {
      if (overload.py_function().is_none()) {
        continue;
      }
      std::string overload_id = overload.overload_id();
      if (!impls.insert({overload_id, overload.py_function()}).second) {
        return absl::AlreadyExistsError(
            absl::StrCat("An implementation for function overload '",
                         overload_id, "' already exists."));
      }
    }
  }

  for (const auto& [overload_id, py_function] : function_impls) {
    if (!impls.insert({overload_id, py_function}).second) {
      return absl::AlreadyExistsError(
          absl::StrCat("An implementation for function overload '", overload_id,
                       "' already exists."));
    }
  }
  return std::shared_ptr<PyCelEnvInternal>(
      new PyCelEnvInternal(PyCelEnvConfig(config), options, py_descriptor_pool,
                           std::move(extension_handles), impls));
}

absl::StatusOr<std::unique_ptr<cel::Compiler>> PyCelEnvInternal::BuildCompiler()
    const {
  const cel::Config& config = env_config_.GetConfig();

  CEL_PYTHON_ASSIGN_OR_RETURN(
      std::unique_ptr<cel::CompilerBuilder> compiler_builder,
      cel_env_.NewCompilerBuilder());

  cel::TypeCheckerBuilder& checker_builder =
      compiler_builder->GetCheckerBuilder();

  cel::ExpressionContainer container;
  const auto& container_config = config.GetContainerConfig();
  if (!container_config.IsEmpty()) {
    CEL_PYTHON_RETURN_IF_ERROR(container.SetContainer(container_config.name));
    for (const auto& abbr : container_config.abbreviations) {
      CEL_PYTHON_RETURN_IF_ERROR(container.AddAbbreviation(abbr));
    }
    for (const auto& alias : container_config.aliases) {
      CEL_PYTHON_RETURN_IF_ERROR(
          container.AddAlias(alias.alias, alias.qualified_name));
    }
  }
  checker_builder.SetExpressionContainer(std::move(container));

  return compiler_builder->Build();
}

absl::StatusOr<const cel::Compiler*> PyCelEnvInternal::GetCompiler() const {
  absl::call_once(compiler_once_, [this] { compiler_ = BuildCompiler(); });
  if (!compiler_.ok()) {
    return compiler_.status();
  }
  return (*compiler_).get();
}

absl::StatusOr<std::unique_ptr<cel::Runtime>> PyCelEnvInternal::BuildRuntime(
    RuntimeMode runtime_mode) const {
  if (options_.comprehension_max_iterations < 0) {
    return absl::InvalidArgumentError(
        "comprehension_max_iterations must be >= 0");
  }
  cel::RuntimeOptions opts;
  opts.container = env_config_.GetConfig().GetContainerConfig().name;
  opts.enable_empty_wrapper_null_unboxing = true;
  opts.enable_qualified_type_identifiers = true;
  opts.enable_timestamp_duration_overflow_errors = true;
  opts.comprehension_max_iterations = options_.comprehension_max_iterations;
  switch (runtime_mode) {
    case kStandard:
      break;
    case kStandardIgnoreWarnings:
      opts.fail_on_warnings = false;
      break;
  }
  CEL_PYTHON_ASSIGN_OR_RETURN(cel::RuntimeBuilder builder,
                              cel_env_runtime_.CreateRuntimeBuilder(opts));
  CEL_PYTHON_RETURN_IF_ERROR(cel::EnableReferenceResolver(
      builder, cel::ReferenceResolverEnabled::kAlways));

  // The local arena is only used as scratch space for intermediate cel::Type
  // objects in TypeInfoToType. Parameters only retain cel::Kind (enum), and
  // return types are converted to self-contained PyCelType value objects.
  google::protobuf::Arena arena;
  for (const cel::Config::FunctionConfig& function_config :
       GetEnvConfig().GetConfig().GetFunctionConfigs()) {
    for (const cel::Config::FunctionOverloadConfig& overload_config :
         function_config.overload_configs) {
      std::vector<cel::Kind> param_kinds;
      param_kinds.reserve(overload_config.parameters.size());
      for (const cel::Config::TypeInfo& parameter :
           overload_config.parameters) {
        CEL_PYTHON_ASSIGN_OR_RETURN(
            cel::Type type,
            cel::TypeInfoToType(parameter, descriptor_pool_.get(), &arena));
        cel::Kind kind = static_cast<cel::Kind>(type.kind());
        if (kind == cel::Kind::kDyn || kind == cel::Kind::kTypeParam) {
          kind = cel::Kind::kAny;
        }
        param_kinds.push_back(kind);
      }
      cel::FunctionDescriptor descriptor(
          function_config.name, overload_config.is_member_function, param_kinds,
          kFunctionDescriptorOptions);
      auto it = function_impls_.find(overload_config.overload_id);
      if (it == function_impls_.end()) {
        CEL_PYTHON_RETURN_IF_ERROR(
            builder.function_registry().RegisterLazyFunction(descriptor));
        continue;
      }
      CEL_PYTHON_ASSIGN_OR_RETURN(
          cel::Type return_type,
          cel::TypeInfoToType(overload_config.return_type,
                              descriptor_pool_.get(), &arena));
      CEL_PYTHON_RETURN_IF_ERROR(builder.function_registry().Register(
          descriptor, std::make_unique<PyCelFunctionAdapter>(
                          function_config.name,
                          PyCelType::FromCelType(return_type), it->second)));
    }
  }
  return std::move(builder).Build();
}

absl::StatusOr<const cel::Runtime*> PyCelEnvInternal::GetRuntime(
    RuntimeMode runtime_mode) const {
  switch (runtime_mode) {
    case kStandard:
      absl::call_once(standard_runtime_once_,
                      [this] { standard_runtime_ = BuildRuntime(kStandard); });
      if (!standard_runtime_.ok()) {
        return standard_runtime_.status();
      }
      return (*standard_runtime_).get();
    case kStandardIgnoreWarnings:
      absl::call_once(standard_ignore_warnings_runtime_once_, [this] {
        standard_ignore_warnings_runtime_ =
            BuildRuntime(kStandardIgnoreWarnings);
      });
      if (!standard_ignore_warnings_runtime_.ok()) {
        return standard_ignore_warnings_runtime_.status();
      }
      return (*standard_ignore_warnings_runtime_).get();
  }
}

const PyCelType& PyCelEnvInternal::GetVariableType(
    const std::string& name) const {
  auto it = variable_types_.find(name);
  if (it != variable_types_.end()) {
    return it->second;
  }
  return PyCelType::Dyn();
}

CelExtensionHandle::CelExtensionHandle(PyObject* extension)
    : py_extension_(extension), cel_extension_(nullptr) {
  ABSL_CHECK(PyGILState_Check());
  Py_INCREF(py_extension_);
}

CelExtensionHandle::CelExtensionHandle(CelExtensionHandle&& other)
    : py_extension_(other.py_extension_), cel_extension_(other.cel_extension_) {
  other.py_extension_ = nullptr;
  other.cel_extension_ = nullptr;
}

CelExtensionHandle::~CelExtensionHandle() {
  if (py_extension_ != nullptr) {
    if (!PyGILState_Check()) {
      py::gil_scoped_acquire acquire;
      Py_DECREF(py_extension_);
    } else {
      Py_DECREF(py_extension_);
    }
  }
}

absl::StatusOr<CelExtension*> CelExtensionHandle::GetExtension() {
  if (cel_extension_) {
    return cel_extension_;
  }

  if (Py_IsNone(py_extension_)) {
    return absl::InvalidArgumentError("Provided extension is None");
  }

  // First, check if the object is a CelExtension (extension implemented in
  // Python)
  absl::Status status_py_cel_extension;
  try {
    pybind11::handle handle = pybind11::handle(py_extension_);
    return handle.cast<PyCelPythonExtension*>();
  } catch (const pybind11::cast_error& e) {
    status_py_cel_extension = absl::InvalidArgumentError(e.what());
  }

  // If that fails, check if the object is a pybind11 wrapper for
  // CelExtension.
  absl::Status status_cc_cel_extension;
  try {
    pybind11::handle handle = pybind11::handle(py_extension_);
    return handle.cast<CelExtension*>();
  } catch (const pybind11::cast_error& e) {
    status_cc_cel_extension = absl::InvalidArgumentError(e.what());
  }

  PyTypeObject* py_type = Py_TYPE(py_extension_);
  return absl::InternalError(absl::StrCat(
      "Failed to cast ", py_type ? py_type->tp_name : "unknown",
      " either as a Python CelExtension instance (",
      status_py_cel_extension.ToString(), ") or as a pybind11 wrapper (",
      status_cc_cel_extension.ToString(), ")"));
}

}  // namespace cel_python
