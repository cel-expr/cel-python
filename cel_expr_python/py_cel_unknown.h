/*
 * Copyright 2026 Google LLC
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

#ifndef THIRD_PARTY_CEL_PYTHON_PY_CEL_UNKNOWN_H_
#define THIRD_PARTY_CEL_PYTHON_PY_CEL_UNKNOWN_H_

#include <Python.h>  // IWYU pragma: keep - Needed for PyObject

#include <memory>
#include <string>
#include <vector>

#include "base/attribute.h"
#include "common/value.h"
#include "cel_expr_python/py_cel_arena.h"
#include <pybind11/pybind11.h>

namespace cel_python {

// Represents a concrete CEL attribute path used to query an `Unknown` value.
class PyCelAttribute {
 public:
  explicit PyCelAttribute(pybind11::handle variable);

  PyCelAttribute QualString(pybind11::handle value) const;
  PyCelAttribute QualInt(pybind11::handle value) const;
  PyCelAttribute QualUint(pybind11::handle value) const;
  PyCelAttribute QualBool(pybind11::handle value) const;

  cel::Attribute ToCelAttribute() const;

  pybind11::object Equals(pybind11::handle other) const;
  pybind11::ssize_t Hash() const;
  std::string ToString() const;
  std::string Repr() const;

 private:
  PyCelAttribute(std::string variable,
                 std::vector<cel::AttributeQualifier> qualifiers);

  std::string variable_;
  std::vector<cel::AttributeQualifier> qualifiers_;
};

// Represents a CEL attribute pattern (possibly containing wildcards) used to
// declare unknown inputs on an `Activation` or `Expression.eval()`.
class PyCelAttributePattern {
 public:
  explicit PyCelAttributePattern(pybind11::handle variable);

  PyCelAttributePattern QualString(pybind11::handle value) const;
  PyCelAttributePattern QualInt(pybind11::handle value) const;
  PyCelAttributePattern QualUint(pybind11::handle value) const;
  PyCelAttributePattern QualBool(pybind11::handle value) const;
  PyCelAttributePattern QualWildcard() const;

  cel::AttributePattern ToCelAttributePattern() const;

  pybind11::object Equals(pybind11::handle other) const;
  std::string ToString() const;
  std::string Repr() const;

 private:
  PyCelAttributePattern(std::string variable,
                        std::vector<cel::AttributeQualifierPattern> qualifiers);

  std::string variable_;
  std::vector<cel::AttributeQualifierPattern> qualifiers_;
};

// Wraps a `cel::UnknownValue` without eagerly materializing `AttributeSet` or
// `FunctionResultSet`. Retains a reference to the `PyCelArena` that owns the
// underlying `UnknownValue` nodes.
class PyCelUnknown {
 public:
  static void DefinePythonBindings(pybind11::module& m);

  PyCelUnknown(cel::UnknownValue unknown_value,
               std::shared_ptr<PyCelArena> arena);

  cel::AttributePattern::MatchType MatchAttribute(
      pybind11::handle attribute) const;
  bool HasFunction(pybind11::handle name) const;
  std::vector<std::string> Needed() const;

  pybind11::object Equals(pybind11::handle other) const;
  std::string ToString() const;

  static std::string FormatUnknownValue(const cel::UnknownValue& unknown_value);

 private:
  static std::vector<std::string> FormatNeeded(
      const cel::UnknownValue& unknown_value);

  cel::UnknownValue unknown_value_;
  std::shared_ptr<PyCelArena> arena_;
};

// Converts an optional Python iterable (excluding str, bytes, bytearray,
// memoryview, and Mapping) of `str | AttributePattern` into a vector of
// `cel::AttributePattern`.
std::vector<cel::AttributePattern> ExtractUnknownPatterns(
    pybind11::handle unknowns);

// Returns an owning reference to `cel.UnknownFunctionResultError` for the
// current Python interpreter, or an empty `pybind11::object` if
// `PyCelUnknown::DefinePythonBindings` has not been called yet. Must be called
// with an active Python thread state (and with the GIL held in GIL-enabled
// builds). Preserves any active Python exception state.
pybind11::object GetUnknownFunctionResultErrorType();

}  // namespace cel_python

#endif  // THIRD_PARTY_CEL_PYTHON_PY_CEL_UNKNOWN_H_
