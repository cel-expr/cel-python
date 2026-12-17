/*
 * Copyright 2025 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *      http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */
#ifndef THIRD_PARTY_CEL_PYTHON_PY_ERROR_STATUS_H_
#define THIRD_PARTY_CEL_PYTHON_PY_ERROR_STATUS_H_

#include <Python.h>  // IWYU pragma: keep - Needed for PyObject

#include <utility>

#include "absl/status/status.h"
#include "absl/status/statusor.h"
#include "cel_expr_python/status_macros.h"
#include <pybind11/pybind11.h>

#define PY_CEL_PYTHON_ASSIGN_OR_RETURN(...)     \
  CEL_PYTHON_RETURN_IF_ERROR(PyErr_toStatus()); \
  CEL_PYTHON_ASSIGN_OR_RETURN(__VA_ARGS__);     \
  CEL_PYTHON_RETURN_IF_ERROR(PyErr_toStatus());

namespace cel_python {

// Eagerly initializes pybind11 internal data structures (type casters,
// exception translation tables, and instance maps) during module
// initialization.
//
// This guarantees that pybind11's global internals are initialized on the main
// thread at import time, preventing data races or lazy-initialization
// contention when Status/exception conversions occur concurrently across
// multiple threads.
inline void InitPyErrorStatus() { pybind11::detail::get_internals(); }

// A custom exception type that can be thrown from C++ to Python.
// This allows us to propagate absl::Status through pybind11 without introducing
// a dependency on pybind11_abseil:status_casters.
class PYBIND11_EXPORT_EXCEPTION PyCelError
    : public pybind11::builtin_exception {
 public:
  explicit PyCelError(const absl::Status& status);

  void set_error() const override;

 private:
  PyObject* py_err_type_;
};

PyCelError StatusToException(const absl::Status& status);
void ThrowIfError(const absl::Status& status);

template <typename T>
T ThrowIfError(absl::StatusOr<T> status_or) {
  if (!status_or.ok()) {
    throw cel_python::StatusToException(status_or.status());
  }
  return std::move(*status_or);
}

absl::Status PyErr_toStatus();

// Checks if there is a pending Python exception, and if so, stores it for a
// later `PyErr_toStatus` call and clears the exception in order for the
// runtime to be able to continue.
void PyErr_noteAndClear();

}  // namespace cel_python

#endif  // THIRD_PARTY_CEL_PYTHON_PY_ERROR_STATUS_H_
