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

#include "cel_expr_python/py_cel_unknown.h"

#include <Python.h>  // IWYU pragma: keep - Needed for PyObject

#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <limits>
#include <memory>
#include <string>
#include <utility>
#include <vector>

#include "absl/hash/hash.h"
#include "absl/strings/str_cat.h"
#include "absl/strings/str_format.h"
#include "absl/strings/str_join.h"
#include "absl/strings/string_view.h"
#include "base/attribute.h"
#include "common/kind.h"
#include "common/value.h"
#include "cel_expr_python/py_cel_arena.h"
#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

namespace cel_python {

namespace py = ::pybind11;

namespace {

constexpr char kUnknownFunctionResultErrorStateKey[] =
    "_cel_python_unknown_function_result_error_type";

std::string ParseString(py::handle value, const char* context) {
  if (!PyUnicode_Check(value.ptr())) {
    throw py::type_error(absl::StrFormat("%s expects a str", context));
  }
  Py_ssize_t size = 0;
  const char* data = PyUnicode_AsUTF8AndSize(value.ptr(), &size);
  if (data == nullptr) {
    throw py::error_already_set();
  }
  return std::string(data, static_cast<size_t>(size));
}

int64_t ParseIntQualifier(py::handle value, const char* method_name) {
  if (!PyLong_Check(value.ptr()) || PyBool_Check(value.ptr())) {
    throw py::type_error(absl::StrFormat("%s expects an int", method_name));
  }
  int64_t val = PyLong_AsLongLong(value.ptr());
  if (val == -1 && PyErr_Occurred()) {
    throw py::error_already_set();
  }
  return val;
}

uint64_t ParseUintQualifier(py::handle value, const char* method_name) {
  if (!PyLong_Check(value.ptr()) || PyBool_Check(value.ptr())) {
    throw py::type_error(
        absl::StrFormat("%s expects a non-negative int", method_name));
  }
  int overflow = 0;
  int64_t signed_val = PyLong_AsLongLongAndOverflow(value.ptr(), &overflow);
  if (PyErr_Occurred()) {
    throw py::error_already_set();
  }
  if (overflow < 0 || (overflow == 0 && signed_val < 0)) {
    throw py::value_error(
        absl::StrFormat("%s requires a non-negative integer", method_name));
  }
  uint64_t val = PyLong_AsUnsignedLongLong(value.ptr());
  if (val == std::numeric_limits<uint64_t>::max() && PyErr_Occurred()) {
    throw py::error_already_set();
  }
  return val;
}

bool ParseBoolQualifier(py::handle value, const char* method_name) {
  if (!PyBool_Check(value.ptr())) {
    throw py::type_error(absl::StrFormat("%s expects a bool", method_name));
  }
  return value.ptr() == Py_True;
}

template <typename Q>
std::vector<Q> AppendQualifiers(const std::vector<Q>& existing, Q next) {
  std::vector<Q> qualifiers;
  qualifiers.reserve(existing.size() + 1);
  qualifiers.insert(qualifiers.end(), existing.begin(), existing.end());
  qualifiers.push_back(std::move(next));
  return qualifiers;
}

}  // namespace

PyCelAttribute::PyCelAttribute(py::handle variable)
    : variable_(ParseString(variable, "Attribute() variable")) {
  if (variable_.empty()) {
    throw py::value_error("variable name must not be empty");
  }
}

PyCelAttribute::PyCelAttribute(std::string variable,
                               std::vector<cel::AttributeQualifier> qualifiers)
    : variable_(std::move(variable)), qualifiers_(std::move(qualifiers)) {}

PyCelAttribute PyCelAttribute::QualString(py::handle value) const {
  return PyCelAttribute(
      variable_,
      AppendQualifiers(qualifiers_, cel::AttributeQualifier::OfString(
                                        ParseString(value, "qual_string"))));
}

PyCelAttribute PyCelAttribute::QualInt(py::handle value) const {
  return PyCelAttribute(
      variable_,
      AppendQualifiers(qualifiers_, cel::AttributeQualifier::OfInt(
                                        ParseIntQualifier(value, "qual_int"))));
}

PyCelAttribute PyCelAttribute::QualUint(py::handle value) const {
  return PyCelAttribute(
      variable_, AppendQualifiers(qualifiers_,
                                  cel::AttributeQualifier::OfUint(
                                      ParseUintQualifier(value, "qual_uint"))));
}

PyCelAttribute PyCelAttribute::QualBool(py::handle value) const {
  return PyCelAttribute(
      variable_, AppendQualifiers(qualifiers_,
                                  cel::AttributeQualifier::OfBool(
                                      ParseBoolQualifier(value, "qual_bool"))));
}

cel::Attribute PyCelAttribute::ToCelAttribute() const {
  return cel::Attribute(variable_, qualifiers_);
}

py::object PyCelAttribute::Equals(py::handle other) const {
  if (!py::isinstance<PyCelAttribute>(other)) {
    return py::reinterpret_borrow<py::object>(Py_NotImplemented);
  }
  const PyCelAttribute& other_attr = other.cast<const PyCelAttribute&>();
  return py::bool_(ToCelAttribute() == other_attr.ToCelAttribute());
}

py::ssize_t PyCelAttribute::Hash() const {
  size_t h = absl::HashOf(variable_, qualifiers_.size());
  for (const cel::AttributeQualifier& q : qualifiers_) {
    h = absl::HashOf(h, static_cast<int>(q.kind()));
    switch (q.kind()) {
      case cel::Kind::kInt:
        h = absl::HashOf(h, q.GetInt());
        break;
      case cel::Kind::kUint:
        h = absl::HashOf(h, q.GetUint());
        break;
      case cel::Kind::kString:
        h = absl::HashOf(h, q.GetString());
        break;
      case cel::Kind::kBool:
        h = absl::HashOf(h, q.GetBool());
        break;
      default:
        break;
    }
  }
  return static_cast<py::ssize_t>(h);
}

std::string PyCelAttribute::ToString() const {
  return ToCelAttribute().ToString();
}

std::string PyCelAttribute::Repr() const {
  return absl::StrFormat("Attribute(%s)",
                         py::repr(py::str(ToString())).cast<std::string>());
}

PyCelAttributePattern::PyCelAttributePattern(py::handle variable)
    : variable_(ParseString(variable, "AttributePattern() variable")) {
  if (variable_.empty()) {
    throw py::value_error("variable name must not be empty");
  }
}

PyCelAttributePattern::PyCelAttributePattern(
    std::string variable,
    std::vector<cel::AttributeQualifierPattern> qualifiers)
    : variable_(std::move(variable)), qualifiers_(std::move(qualifiers)) {}

PyCelAttributePattern PyCelAttributePattern::QualString(
    py::handle value) const {
  return PyCelAttributePattern(
      variable_,
      AppendQualifiers(qualifiers_, cel::AttributeQualifierPattern::OfString(
                                        ParseString(value, "qual_string"))));
}

PyCelAttributePattern PyCelAttributePattern::QualInt(py::handle value) const {
  return PyCelAttributePattern(
      variable_,
      AppendQualifiers(qualifiers_, cel::AttributeQualifierPattern::OfInt(
                                        ParseIntQualifier(value, "qual_int"))));
}

PyCelAttributePattern PyCelAttributePattern::QualUint(py::handle value) const {
  return PyCelAttributePattern(
      variable_, AppendQualifiers(qualifiers_,
                                  cel::AttributeQualifierPattern::OfUint(
                                      ParseUintQualifier(value, "qual_uint"))));
}

PyCelAttributePattern PyCelAttributePattern::QualBool(py::handle value) const {
  return PyCelAttributePattern(
      variable_, AppendQualifiers(qualifiers_,
                                  cel::AttributeQualifierPattern::OfBool(
                                      ParseBoolQualifier(value, "qual_bool"))));
}

PyCelAttributePattern PyCelAttributePattern::QualWildcard() const {
  return PyCelAttributePattern(
      variable_, AppendQualifiers(qualifiers_,
                                  cel::AttributeQualifierPattern::Wildcard()));
}

cel::AttributePattern PyCelAttributePattern::ToCelAttributePattern() const {
  return cel::AttributePattern(variable_, qualifiers_);
}

py::object PyCelAttributePattern::Equals(py::handle other) const {
  if (!py::isinstance<PyCelAttributePattern>(other)) {
    return py::reinterpret_borrow<py::object>(Py_NotImplemented);
  }
  const PyCelAttributePattern& other_pat =
      other.cast<const PyCelAttributePattern&>();
  return py::bool_(ToCelAttributePattern() ==
                   other_pat.ToCelAttributePattern());
}

std::string PyCelAttributePattern::ToString() const {
  return ToCelAttributePattern().ToString();
}

std::string PyCelAttributePattern::Repr() const {
  return absl::StrFormat("AttributePattern(%s)",
                         py::repr(py::str(ToString())).cast<std::string>());
}

void PyCelUnknown::DefinePythonBindings(py::module& m) {
  py::enum_<cel::AttributePattern::MatchType>(m, "MatchType")
      .value("NONE", cel::AttributePattern::MatchType::NONE)
      .value("PARTIAL", cel::AttributePattern::MatchType::PARTIAL)
      .value("FULL", cel::AttributePattern::MatchType::FULL);

  py::class_<PyCelAttribute>(m, "Attribute")
      .def(py::init<py::handle>(), py::arg("variable"))
      .def("qual_string", &PyCelAttribute::QualString, py::arg("value"))
      .def("qual_int", &PyCelAttribute::QualInt, py::arg("value"))
      .def("qual_uint", &PyCelAttribute::QualUint, py::arg("value"))
      .def("qual_bool", &PyCelAttribute::QualBool, py::arg("value"))
      .def("__eq__", &PyCelAttribute::Equals, py::is_operator())
      .def("__hash__", &PyCelAttribute::Hash)
      .def("__str__", &PyCelAttribute::ToString)
      .def("__repr__", &PyCelAttribute::Repr);

  py::class_<PyCelAttributePattern>(m, "AttributePattern")
      .def(py::init<py::handle>(), py::arg("variable"))
      .def("qual_string", &PyCelAttributePattern::QualString, py::arg("value"))
      .def("qual_int", &PyCelAttributePattern::QualInt, py::arg("value"))
      .def("qual_uint", &PyCelAttributePattern::QualUint, py::arg("value"))
      .def("qual_bool", &PyCelAttributePattern::QualBool, py::arg("value"))
      .def("qual_wildcard", &PyCelAttributePattern::QualWildcard)
      .def("__eq__", &PyCelAttributePattern::Equals, py::is_operator())
      .def("__str__", &PyCelAttributePattern::ToString)
      .def("__repr__", &PyCelAttributePattern::Repr);

  py::class_<PyCelUnknown>(m, "Unknown")
      .def("match_attribute", &PyCelUnknown::MatchAttribute,
           py::arg("attribute"))
      .def("has_function", &PyCelUnknown::HasFunction, py::arg("name"))
      .def("needed", &PyCelUnknown::Needed)
      .def("__eq__", &PyCelUnknown::Equals, py::is_operator())
      .def("__repr__", &PyCelUnknown::ToString);

  std::string exc_name = absl::StrCat(m.attr("__name__").cast<std::string>(),
                                      ".UnknownFunctionResultError");
  PyObject* exc_type =
      PyErr_NewException(exc_name.c_str(), PyExc_Exception, /*dict=*/nullptr);
  if (exc_type == nullptr) {
    throw py::error_already_set();
  }
  py::object exc_obj = py::reinterpret_steal<py::object>(exc_type);
  m.add_object("UnknownFunctionResultError", exc_obj);

  PyInterpreterState* interp = PyInterpreterState_Get();
  PyObject* state_dict =
      interp != nullptr ? PyInterpreterState_GetDict(interp) : nullptr;
  if (state_dict == nullptr) {
    if (!PyErr_Occurred()) {
      PyErr_SetString(PyExc_SystemError,
                      "Failed to access Python interpreter state dict");
    }
    throw py::error_already_set();
  }
  if (PyDict_SetItemString(state_dict, kUnknownFunctionResultErrorStateKey,
                           exc_obj.ptr()) != 0) {
    throw py::error_already_set();
  }
}

PyCelUnknown::PyCelUnknown(cel::UnknownValue unknown_value,
                           std::shared_ptr<PyCelArena> arena)
    : unknown_value_(std::move(unknown_value)), arena_(std::move(arena)) {}

cel::AttributePattern::MatchType PyCelUnknown::MatchAttribute(
    py::handle attribute) const {
  if (PyUnicode_Check(attribute.ptr())) {
    std::string var = ParseString(attribute, "match_attribute");
    if (var.empty()) {
      return cel::AttributePattern::MatchType::NONE;
    }
    return unknown_value_.MatchAttribute(cel::Attribute(std::move(var)));
  }
  if (py::isinstance<PyCelAttribute>(attribute)) {
    return unknown_value_.MatchAttribute(
        attribute.cast<const PyCelAttribute&>().ToCelAttribute());
  }
  throw py::type_error("attribute must be a str or cel.Attribute");
}

bool PyCelUnknown::HasFunction(py::handle name) const {
  return unknown_value_.ContainsFunction(ParseString(name, "has_function"));
}

std::vector<std::string> PyCelUnknown::Needed() const {
  return FormatNeeded(unknown_value_);
}

py::object PyCelUnknown::Equals(py::handle other) const {
  if (!py::isinstance<PyCelUnknown>(other)) {
    return py::reinterpret_borrow<py::object>(Py_NotImplemented);
  }
  const PyCelUnknown& other_unk = other.cast<const PyCelUnknown&>();
  return py::bool_(unknown_value_ == other_unk.unknown_value_);
}

std::string PyCelUnknown::ToString() const {
  return FormatUnknownValue(unknown_value_);
}

std::vector<std::string> PyCelUnknown::FormatNeeded(
    const cel::UnknownValue& unknown_value) {
  std::vector<std::string> items;
  unknown_value.ForEachAttributeString(
      [&items](absl::string_view attr) { items.emplace_back(attr); });
  unknown_value.ForEachFunction([&items](absl::string_view fn) {
    items.push_back(absl::StrCat(fn, "(...)"));
  });
  std::sort(items.begin(), items.end());
  return items;
}

std::string PyCelUnknown::FormatUnknownValue(
    const cel::UnknownValue& unknown_value) {
  return absl::StrCat("Unknown(",
                      absl::StrJoin(FormatNeeded(unknown_value), ", "), ")");
}

std::vector<cel::AttributePattern> ExtractUnknownPatterns(py::handle unknowns) {
  std::vector<cel::AttributePattern> patterns;
  if (!unknowns || unknowns.is_none()) {
    return patterns;
  }
  if (PyUnicode_Check(unknowns.ptr()) || PyBytes_Check(unknowns.ptr()) ||
      PyByteArray_Check(unknowns.ptr()) || PyMemoryView_Check(unknowns.ptr()) ||
      PyDict_Check(unknowns.ptr()) ||
      py::isinstance(unknowns,
                     py::module::import("collections.abc").attr("Mapping"))) {
    throw py::type_error(
        "unknowns must be a sequence or iterable of str or "
        "cel.AttributePattern, not str, bytes, bytearray, memoryview, or "
        "Mapping");
  }
  py::iterator it = py::iter(unknowns);
  if (PyList_Check(unknowns.ptr())) {
    patterns.reserve(static_cast<size_t>(PyList_GET_SIZE(unknowns.ptr())));
  } else if (PyTuple_Check(unknowns.ptr())) {
    patterns.reserve(static_cast<size_t>(PyTuple_GET_SIZE(unknowns.ptr())));
  }
  while (it != py::iterator::sentinel()) {
    py::handle item = *it;
    if (PyUnicode_Check(item.ptr())) {
      std::string var = ParseString(item, "unknowns element");
      if (var.empty()) {
        throw py::value_error("unknown variable name must not be empty");
      }
      patterns.emplace_back(std::move(var));
    } else if (py::isinstance<PyCelAttributePattern>(item)) {
      patterns.push_back(
          item.cast<const PyCelAttributePattern&>().ToCelAttributePattern());
    } else {
      throw py::type_error(
          "unknowns elements must be str or cel.AttributePattern");
    }
    ++it;
  }
  return patterns;
}

py::object GetUnknownFunctionResultErrorType() {
  py::error_scope err_scope;
  PyInterpreterState* interp = PyInterpreterState_Get();
  PyObject* state_dict =
      interp != nullptr ? PyInterpreterState_GetDict(interp) : nullptr;
  if (state_dict == nullptr) {
    PyErr_Clear();
    return py::object();
  }
#if PY_VERSION_HEX >= 0x030D00A1
  PyObject* exc_type = nullptr;
  if (PyDict_GetItemStringRef(state_dict, kUnknownFunctionResultErrorStateKey,
                              &exc_type) <= 0) {
    PyErr_Clear();
    return py::object();
  }
  return py::reinterpret_steal<py::object>(exc_type);
#else
  PyObject* key = PyUnicode_FromString(kUnknownFunctionResultErrorStateKey);
  if (key == nullptr) {
    PyErr_Clear();
    return py::object();
  }
  PyObject* exc_type = PyDict_GetItemWithError(state_dict, key);
  Py_DECREF(key);
  if (exc_type == nullptr) {
    PyErr_Clear();
    return py::object();
  }
  return py::reinterpret_borrow<py::object>(exc_type);
#endif
}

}  // namespace cel_python
