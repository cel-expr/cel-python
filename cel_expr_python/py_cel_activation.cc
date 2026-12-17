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

#include "cel_expr_python/py_cel_activation.h"

#include <Python.h>  // IWYU pragma: keep - Needed for PyObject

#include <memory>
#include <string>
#include <unordered_map>
#include <utility>
#include <vector>

#include "absl/log/absl_check.h"
#include "absl/status/status.h"
#include "absl/strings/string_view.h"
#include "base/attribute.h"
#include "common/function_descriptor.h"
#include "common/kind.h"
#include "cel_expr_python/py_cel_arena.h"
#include "cel_expr_python/py_cel_env_internal.h"
#include "cel_expr_python/py_cel_function.h"
#include "cel_expr_python/py_cel_value_provider.h"
#include "cel_expr_python/py_error_status.h"
#include "google/protobuf/arena.h"
#include "google/protobuf/descriptor.h"
#include "google/protobuf/message.h"

namespace cel_python {

namespace py = ::pybind11;

static const cel::FunctionDescriptorOptions kFunctionDescriptorOptions = {
    .is_strict = true, .is_contextual = true};

void PyCelActivation::DefinePythonBindings(py::module& m) {
  py::class_<PyCelActivation, std::shared_ptr<PyCelActivation>>(m,
                                                                "Activation");
}

PyCelActivation::PyCelActivation(
    std::shared_ptr<PyCelEnvInternal> env,
    const std::unordered_map<std::string, PyObject*>& data,
    const std::vector<std::shared_ptr<PyCelFunction>>& functions,
    const std::shared_ptr<PyCelArena>& arena,
    const std::vector<cel::AttributePattern>& unknown_patterns)
    : env_(std::move(env)), arena_(std::move(arena)) {
  ABSL_CHECK(PyGILState_Check());
  for (const auto& [name, value] : data) {
    auto provider = std::make_unique<PyCelValueProvider>(name, value, env_);
    activation_.InsertOrAssignValueProvider(
        name,
        [p = std::move(provider)](
            absl::string_view, const google::protobuf::DescriptorPool* descriptor_pool,
            google::protobuf::MessageFactory* message_factory, google::protobuf::Arena* arena) {
          return p->Provide(descriptor_pool, message_factory, arena);
        });
  }

  for (const auto& function : functions) {
    std::vector<cel::Kind> parameters;
    for (const auto& parameter : function->parameters()) {
      if (parameter.GetKind() == cel::Kind::kDyn ||
          parameter.GetKind() == cel::Kind::kTypeParam) {
        parameters.push_back(cel::Kind::kAny);
      } else {
        parameters.push_back(parameter.GetKind());
      }
    }
    cel::FunctionDescriptor func_descriptor(function->function_name(),
                                            function->is_member(), parameters,
                                            kFunctionDescriptorOptions);
    activation_.InsertFunction(
        func_descriptor, std::make_unique<PyCelFunctionAdapter>(
                             function->function_name(), function->return_type(),
                             function->impl()));
  }

  if (!unknown_patterns.empty()) {
    if (!env_->GetOptions().enable_unknowns) {
      ThrowIfError(absl::InvalidArgumentError(
          "unknowns cannot be provided when Options.enable_unknowns is False"));
    }
    ThrowIfError(activation_.SetUnknownPatterns(unknown_patterns));
    has_unknown_patterns_ = true;
  }
};

PyCelActivation::~PyCelActivation() = default;

std::shared_ptr<PyCelEnvInternal> PyCelActivation::GetEnv() const {
  return env_;
}

}  // namespace cel_python
