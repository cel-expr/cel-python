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
#include "cel_expr_python/py_cel_arena.h"
#include "cel_expr_python/py_cel_env.h"
#include "cel_expr_python/py_cel_env_config.h"
#include "cel_expr_python/py_cel_expression.h"
#include "cel_expr_python/py_cel_function.h"
#include "cel_expr_python/py_cel_function_decl.h"
#include "cel_expr_python/py_cel_optional.h"
#include "cel_expr_python/py_cel_options.h"
#include "cel_expr_python/py_cel_overload.h"
#include "cel_expr_python/py_cel_python_extension.h"
#include "cel_expr_python/py_cel_type.h"
#include "cel_expr_python/py_cel_unknown.h"
#include "cel_expr_python/py_cel_value.h"
#include "cel_expr_python/py_error_status.h"
#include <pybind11/pybind11.h>

namespace cel_python {

PYBIND11_MODULE(cel, m, pybind11::mod_gil_not_used()) {
  InitPyErrorStatus();
  m.doc() = "Python bindings for CEL.";

  PyCelArena::DefinePythonBindings(m);
  PyCelType::DefinePythonBindings(m);
  PyCelOptional::DefinePythonBindings(m);
  PyCelValue::DefinePythonBindings(m);
  PyCelActivation::DefinePythonBindings(m);
  PyCelExpression::DefinePythonBindings(m);
  PyCelOverload::DefinePythonBindings(m);
  PyCelFunctionDecl::DefinePythonBindings(m);
  PyCelPythonExtension::DefinePythonBindings(m);
  PyCelFunction::DefinePythonBindings(m);
  PyCelOptions::DefinePythonBindings(m);
  PyCelEnvConfig::DefinePythonBindings(m);
  PyCelEnv::DefinePythonBindings(m);
  PyCelUnknown::DefinePythonBindings(m);
}

}  // namespace cel_python
