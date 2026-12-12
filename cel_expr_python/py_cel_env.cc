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

#include "cel_expr_python/py_cel_env.h"

#include <Python.h>  // IWYU pragma: keep - Needed for PyObject

#include <exception>
#include <memory>
#include <optional>
#include <string>
#include <unordered_map>
#include <utility>
#include <vector>

#include "absl/log/absl_check.h"
#include "base/attribute.h"
#include "common/container.h"
#include "compiler/compiler.h"
#include "cel_expr_python/cel_compiler_capsule.h"
#include "cel_expr_python/py_cel_activation.h"
#include "cel_expr_python/py_cel_arena.h"
#include "cel_expr_python/py_cel_env_config.h"
#include "cel_expr_python/py_cel_env_internal.h"
#include "cel_expr_python/py_cel_expression.h"
#include "cel_expr_python/py_cel_function_decl.h"
#include "cel_expr_python/py_cel_options.h"
#include "cel_expr_python/py_cel_type.h"
#include "cel_expr_python/py_cel_unknown.h"
#include "cel_expr_python/py_error_status.h"
#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

namespace cel_python {

namespace py = ::pybind11;

void PyCelEnv::DefinePythonBindings(pybind11::module& m) {
  py::class_<cel::ExpressionContainer>(m, "ExpressionContainer")
      .def(py::init(
               [](const std::string& name,
                  const std::optional<std::vector<std::string>>& abbreviations,
                  const std::optional<
                      std::unordered_map<std::string, std::string>>& aliases) {
                 auto container =
                     ThrowIfError(cel::MakeExpressionContainer(name));

                 if (abbreviations) {
                   for (const auto& abrev : *abbreviations) {
                     ThrowIfError(container.AddAbbreviation(abrev));
                   }
                 }

                 if (aliases) {
                   for (const auto& [alias, full_name] : *aliases) {
                     ThrowIfError(container.AddAlias(alias, full_name));
                   }
                 }

                 return container;
               }),
           py::arg("name") = "", py::arg("abbreviations") = py::none(),
           py::arg("aliases") = py::none())
      .def("container", [](const cel::ExpressionContainer& self) {
        return std::string(self.container());
      });

  py::class_<PyCelEnv, std::shared_ptr<PyCelEnv>> cel_class(m, "Env");
  m.def(
      "NewEnv",
      [](py::object descriptor_pool, std::optional<PyCelEnvConfig>& config,
         std::optional<std::unordered_map<std::string, PyCelType>>& variables,
         std::optional<std::vector<py::object>>& extensions,
         py::object container,
         std::optional<std::vector<std::shared_ptr<PyCelFunctionDecl>>>&
             functions,
         std::optional<std::unordered_map<std::string, py::object>>&
             function_impls,
         std::optional<PyCelOptions>& options) {
        PyObject* pool_ptr;
        if (descriptor_pool.is_none()) {
          // Replicates python's `descriptor_pool.Default()`
          try {
            pool_ptr = py::module::import("google.protobuf.descriptor_pool")
                           .attr("Default")()
                           .ptr();
          } catch (const std::exception& e) {
            // google.protobuf.descriptor_pool is not available.
            pool_ptr = nullptr;
            PyErr_Clear();  // Clear the Python error state.
          }
        } else {
          pool_ptr = descriptor_pool.ptr();
        }

        std::vector<PyObject*> ext_ptrs;
        if (extensions) {
          ext_ptrs.reserve(extensions->size());
          for (const auto& ext : *extensions) {
            ext_ptrs.push_back(ext.ptr());
          }
        }

        cel::ExpressionContainer expr_container;
        if (!container.is_none()) {
          if (py::isinstance<py::str>(container)) {
            expr_container = ThrowIfError(
                cel::MakeExpressionContainer(container.cast<std::string>()));
          } else if (py::isinstance<cel::ExpressionContainer>(container)) {
            expr_container = container.cast<cel::ExpressionContainer>();
          } else {
            throw py::type_error(
                "container must be a string or ExpressionContainer");
          }
        }

        PyCelOptions env_options = options.value_or(PyCelOptions());

        return PyCelEnv(config.value_or(PyCelEnvConfig()), env_options,
                        pool_ptr,
                        std::move(variables).value_or(
                            std::unordered_map<std::string, PyCelType>{}),
                        ext_ptrs, std::move(expr_container),
                        functions.value_or(
                            std::vector<std::shared_ptr<PyCelFunctionDecl>>{}),
                        function_impls.value_or(
                            std::unordered_map<std::string, py::object>{}));
      },
      py::arg("descriptor_pool") = py::none(), py::arg("config") = py::none(),
      py::arg("variables") = py::none(), py::arg("extensions") = py::none(),
      py::arg("container") = py::none(), py::arg("functions") = py::none(),
      py::arg("function_impls") = py::none(), py::arg("options") = py::none());
  cel_class
      .def("config",
           [](PyCelEnv& self) { return self.GetEnv()->GetEnvConfig(); })
      .def("options",
           [](PyCelEnv& self) { return self.GetEnv()->GetOptions(); })
      .def("compile", &PyCelEnv::Compile, py::arg("expression"),
           py::arg("disable_check") = false)
      .def("deserialize", &PyCelEnv::Deserialize, py::arg("serialized"))
      .def("_compiler_capsule",
           [](PyCelEnv& self) {
             std::shared_ptr<PyCelEnvInternal> env = self.GetEnv();
             const cel::Compiler* compiler = nullptr;
             {
               py::gil_scoped_release gil_release;
               compiler = ThrowIfError(env->GetCompiler());
             }
             // Aliasing constructor: the capsule keeps `env`, which owns the
             // compiler, alive.
             return MakeCelCompilerCapsule(
                 std::shared_ptr<const cel::Compiler>(env, compiler));
           })
      .def(
          "Activation",
          [](PyCelEnv& self,
             std::optional<std::unordered_map<std::string, py::object>> data,
             const std::optional<std::vector<std::shared_ptr<PyCelFunction>>>&
                 functions,
             std::shared_ptr<PyCelArena> arena = nullptr,
             const py::object& unknowns = py::none()) {
            std::vector<cel::AttributePattern> unknown_patterns =
                ExtractUnknownPatterns(unknowns);
            if (!arena) {
              arena = NewArena();
            }
            std::unordered_map<std::string, PyObject*> data_ptrs;
            if (data) {
              for (auto const& [key, val] : *data) {
                data_ptrs[key] = val.ptr();
              }
            }
            return self.NewActivation(
                data_ptrs,
                functions.value_or(
                    std::vector<std::shared_ptr<PyCelFunction>>{}),
                arena, unknown_patterns);
          },
          py::arg("data") = py::none(), py::arg("functions") = py::none(),
          py::arg("arena") = nullptr, py::arg("unknowns") = py::none());
}

PyCelEnv::PyCelEnv(
    const PyCelEnvConfig& config, const PyCelOptions& options,
    PyObject* descriptor_pool,
    const std::unordered_map<std::string, PyCelType>& variable_types,
    const std::vector<PyObject*>& extensions,
    cel::ExpressionContainer container,
    const std::vector<std::shared_ptr<PyCelFunctionDecl>>& functions,
    const std::unordered_map<std::string, py::object>& function_impls) {
  env_ = ThrowIfError(PyCelEnvInternal::NewCelEnvInternal(
      config, options, descriptor_pool, std::move(variable_types), extensions,
      std::move(container), std::move(functions), std::move(function_impls)));
  ABSL_CHECK(PyGILState_Check());
}

PyCelEnv::~PyCelEnv() = default;

std::shared_ptr<PyCelActivation> PyCelEnv::NewActivation(
    const std::unordered_map<std::string, PyObject*>& data,
    const std::vector<std::shared_ptr<PyCelFunction>>& functions,
    const std::shared_ptr<PyCelArena>& arena,
    const std::vector<cel::AttributePattern>& unknown_patterns) {
  return std::make_shared<PyCelActivation>(env_, data, functions, arena,
                                           unknown_patterns);
}

PyCelExpression PyCelEnv::Compile(const std::string& cel_expr,
                                  bool disable_check) {
  // Release the GIL before entering C++ compilation to prevent lock
  // inversion/deadlock with DescriptorPool's internal mutex during concurrent
  // multi-threaded compilation.
  //
  // When DescriptorPool performs a descriptor lookup on a cache miss, it calls
  // back into Python via PyDescriptorDatabase (which re-acquires the GIL via
  // PyGILState_Ensure). If another thread were to enter Compile() with the GIL
  // held, it would block on DescriptorPool's internal C++ mutex while holding
  // the GIL, causing an AB-BA deadlock with any thread inside
  // PyDescriptorDatabase waiting for the GIL. Releasing the GIL here guarantees
  // a strict one-way lock hierarchy (DescriptorPool Mutex -> Python GIL).
  py::gil_scoped_release gil_release;
  return ThrowIfError(PyCelExpression::Compile(env_, cel_expr, disable_check));
}

PyCelExpression PyCelEnv::Deserialize(const std::string& serialized_expr) {
  py::gil_scoped_release gil_release;
  return ThrowIfError(PyCelExpression::Deserialize(env_, serialized_expr));
}

}  // namespace cel_python
