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

#include "cel_expr_python/py_cel_value.h"

#include <Python.h>    // IWYU pragma: keep - Needed for PyObject
#include <datetime.h>  // IWYU pragma: keep

#include <cstdint>
#include <memory>
#include <optional>
#include <string>
#include <string_view>
#include <utility>

#include "absl/base/call_once.h"
#include "absl/functional/function_ref.h"
#include "absl/log/absl_check.h"
#include "absl/status/status.h"
#include "absl/status/statusor.h"
#include "absl/strings/str_format.h"
#include "absl/strings/string_view.h"
#include "absl/time/time.h"
#include "absl/types/optional.h"
#include "common/kind.h"
#include "common/type.h"
#include "common/value.h"
#include "common/value_kind.h"
#include "cel_expr_python/free_threading_mutex.h"
#include "cel_expr_python/py_cel_arena.h"
#include "cel_expr_python/py_cel_env_internal.h"
#include "cel_expr_python/py_cel_optional.h"
#include "cel_expr_python/py_cel_type.h"
#include "cel_expr_python/py_cel_unknown.h"
#include "cel_expr_python/py_cel_value_provider.h"
#include "cel_expr_python/py_error_status.h"
#include "cel_expr_python/status_macros.h"
#include "google/protobuf/arena.h"
#include "google/protobuf/descriptor.h"
#include "google/protobuf/message.h"
#include <pybind11/pybind11.h>
#include <pybind11/stl.h>
#include "pybind11_abseil/absl_casters.h"

namespace cel_python {

namespace py = ::pybind11;

namespace {

std::string PyObjectRepr(PyObject* obj) {
  if (obj == nullptr) {
    return "<null>";
  }
  PyObject* repr = PyObject_Repr(obj);
  const char* repr_cstr = repr != nullptr ? PyUnicode_AsUTF8(repr) : nullptr;
  if (repr_cstr == nullptr) {
    PyErr_Clear();
  }
  std::string repr_str = repr_cstr != nullptr ? repr_cstr : "<unknown>";
  Py_XDECREF(repr);
  return repr_str;
}

}  // namespace

void PyCelValue::DefinePythonBindings(py::module& m) {
  py::class_<PyCelValue>(m, "Value")
      .def("type", &PyCelValue::Type)
      .def("value",
           [](PyCelValue& self) {
             PyObject* obj = self.Value();
             if (obj == nullptr) {
               throw py::error_already_set();
             }
             return py::reinterpret_borrow<py::object>(obj);
           })
      .def("plain_value",
           [](PyCelValue& self) {
             PyObject* obj = self.PlainValue();
             if (obj == nullptr) {
               throw py::error_already_set();
             }
             return py::reinterpret_borrow<py::object>(obj);
           })
      .def(
          "__eq__", &PyCelValue::Eq, py::is_operator(),
          R"doc(Compares using Python equality on `.value()`, keeping ERROR values distinct from non-ERROR values.)doc")
      .def(
          "equals", &PyCelValue::Equals, py::arg("other"),
          R"doc(Compares two `Value` instances using CEL equality semantics (e.g., cross-numeric comparisons, `bool != int`, and CEL proto message equality; `ERROR` values compare unequal).)doc")
      .def("__repr__", &PyCelValue::ToString);

  py::class_<PyCelListItemAccessor, PyCelValue>(m, "_CelListItemAccessor");
  py::class_<PyCelMapItemAccessor, PyCelValue>(m, "_CelMapItemAccessor");
}

// Should be called with the GIL held.
PyCelValue::PyCelValue(cel::Value cel_value, std::shared_ptr<PyCelArena> arena,
                       std::shared_ptr<PyCelEnvInternal> env)
    : cel_value_(std::move(cel_value)),
      object_(nullptr),
      plain_object_(nullptr),
      arena_(std::move(arena)),
      env_(std::move(env)) {}

PyCelValue::PyCelValue(PyCelValue&& other) noexcept
    : object_(nullptr), plain_object_(nullptr) {
  FreeThreadingLockGuard lock(other.mutex_);
  cel_value_ = std::move(other.cel_value_);
  arena_ = std::move(other.arena_);
  env_ = std::move(other.env_);
  object_ = other.object_;
  plain_object_ = other.plain_object_;
  other.object_ = nullptr;
  other.plain_object_ = nullptr;
}

PyCelValue::~PyCelValue() {
  if (object_ || plain_object_) {
    if (!PyGILState_Check()) {
      py::gil_scoped_acquire acquire;
      Py_XDECREF(object_);
      Py_XDECREF(plain_object_);
    } else {
      Py_XDECREF(object_);
      Py_XDECREF(plain_object_);
    }
  }
}

PyCelType PyCelValue::Type() { return PyCelType::ForCelValue(cel_value_); }

bool PyCelValue::IsError() { return cel_value_.IsError(); }

PyObject* PyCelValue::Value() {
  ABSL_CHECK(PyGILState_Check());
  FreeThreadingLockGuard lock(mutex_);
  if (object_) {
    return object_;
  }
  object_ = CelValueToPyObject(cel_value_, env_, arena_,
                               /*plain_value=*/false);
  if (object_ == nullptr && !PyErr_Occurred()) {
    PyErr_SetString(PyExc_AssertionError, "Cannot create object");
  }

  return object_;
}

PyObject* PyCelValue::PlainValue() {
  ABSL_CHECK(PyGILState_Check());
  FreeThreadingLockGuard lock(mutex_);
  if (plain_object_) {
    return plain_object_;
  }
  plain_object_ = CelValueToPyObject(cel_value_, env_, arena_,
                                     /*plain_value=*/true);
  if (plain_object_ == nullptr && !PyErr_Occurred()) {
    PyErr_SetString(PyExc_AssertionError, "Cannot create object");
  }

  return plain_object_;
}

cel::Value PyCelValue::GetCelValue() { return cel_value_; }

// Python equality (`==`) compares converted `.value()` objects using Python's
// `__eq__` rules (so e.g. `bool` compares equal to `int`, large `int` vs
// `float` uses exact Python comparison, and protos use Python
// `Message.__eq__`), except that `ERROR` values only compare equal to `ERROR`
// values with matching messages and return `NotImplemented` against plain
// Python objects. Use `Equals()` for CEL in-language equality. Note: `Value()`
// (rather than `PlainValue()`) is used so container elements remain wrapped and
// preserve `ERROR` handling recursively.
py::object PyCelValue::Eq(py::handle other) {
  ABSL_CHECK(PyGILState_Check());
  bool self_is_error = IsError();
  PyObject* other_val = other.ptr();
  if (py::isinstance<PyCelValue>(other)) {
    PyCelValue& other_cel = other.cast<PyCelValue&>();
    if (self_is_error != other_cel.IsError()) {
      return py::reinterpret_borrow<py::object>(Py_False);
    }
    other_val = other_cel.Value();
    if (other_val == nullptr) {
      throw py::error_already_set();
    }
  } else if (self_is_error) {
    // Error values convert to str in Value(), so don't compare them directly
    // against plain str. Returning Py_NotImplemented makes comparison with
    // plain values False while still delegating to custom matchers (e.g.
    // unittest.mock.ANY) via reflected __eq__.
    return py::reinterpret_borrow<py::object>(Py_NotImplemented);
  }
  PyObject* self_val = Value();
  if (self_val == nullptr) {
    throw py::error_already_set();
  }
  PyObject* res = PyObject_RichCompare(self_val, other_val, Py_EQ);
  if (res == nullptr) {
    throw py::error_already_set();
  }
  return py::reinterpret_steal<py::object>(res);
}

bool PyCelValue::Equals(PyCelValue& other) {
  absl::Status status;
  cel::Value result;
  {
    // Release the GIL before calling into C++ DescriptorPool / MessageFactory
    // (e.g., when resolving lazy container items or unpacking Any messages)
    // to maintain the lock hierarchy (DescriptorPool Mutex -> Python GIL).
    py::gil_scoped_release gil_release;
    cel::Value lhs = GetCelValue();
    cel::Value rhs = other.GetCelValue();
    google::protobuf::Arena temp_arena;
    status = lhs.Equal(rhs, env_->GetDescriptorPool(),
                       env_->GetMessageFactory(), &temp_arena, &result);
  }
  ThrowIfError(PyErr_toStatus());
  ThrowIfError(status);
  return result.IsTrue();
}

std::string PyCelValue::ToString() {
  if (cel_value_.IsUnknown()) {
    return PyCelUnknown::FormatUnknownValue(cel_value_.GetUnknown());
  }
  return cel_value_.DebugString();
}

PyCelValueProvider::PyCelValueProvider(std::string name, PyObject* value,
                                       std::shared_ptr<PyCelEnvInternal> env)
    : name_(std::move(name)), py_object_(value), env_(std::move(env)) {
  Py_INCREF(py_object_);
}

PyCelValueProvider::~PyCelValueProvider() {
  if (!PyGILState_Check()) {
    py::gil_scoped_acquire acquire;
    Py_DECREF(py_object_);
  } else {
    Py_DECREF(py_object_);
  }
}

cel::Value PyCelValueProvider::Provide(
    const google::protobuf::DescriptorPool* descriptor_pool,
    google::protobuf::MessageFactory* message_factory, google::protobuf::Arena* arena) const {
  py::gil_scoped_acquire acquire;
  const PyCelType& type = env_->GetVariableType(name_);
  absl::StatusOr<cel::Value> converted_value = PyObjectToCelValue(
      py_object_, type, [this]() { return name_; }, env_, arena);
  if (!converted_value.ok()) {
    return cel::ErrorValue::From(converted_value.status(), arena);
  }
  return *converted_value;
}

PyCelListItemAccessor::PyCelListItemAccessor(
    PyCelListItemAccessor&& other) noexcept
    : PyCelValue(std::move(other)), index_(other.index_) {
  FreeThreadingLockGuard lock(other.mutex_);
  resolved_ = other.resolved_;
  element_value_ = std::move(other.element_value_);
}

void PyCelListItemAccessor::ResolveElementLocked() {
  if (resolved_) {
    return;
  }
  cel::ListValue list = cel_value_.GetList();
  absl::StatusOr<cel::Value> element =
      list.Get(index_, env_->GetDescriptorPool(), env_->GetMessageFactory(),
               arena_->GetArena());
  if (!element.ok()) {
    element_value_ =
        cel::ErrorValue::From(element.status(), arena_->GetArena());
    resolved_ = true;
    return;
  }
  if (element->IsUnknown()) {
    ThrowIfError(
        absl::InternalError("Unknown values are not allowed within lists"));
  }
  element_value_ = element.value();
  resolved_ = true;
}

PyCelType PyCelListItemAccessor::Type() {
  FreeThreadingLockGuard lock(mutex_);
  ResolveElementLocked();
  return PyCelType::ForCelValue(element_value_);
}

bool PyCelListItemAccessor::IsError() {
  FreeThreadingLockGuard lock(mutex_);
  ResolveElementLocked();
  return element_value_.IsError();
}

PyObject* PyCelListItemAccessor::Value() {
  ABSL_CHECK(PyGILState_Check());
  FreeThreadingLockGuard lock(mutex_);
  if (object_) {
    return object_;
  }

  ResolveElementLocked();

  object_ = CelValueToPyObject(element_value_, env_, arena_,
                               /*plain_value=*/false);
  if (object_ == nullptr && !PyErr_Occurred()) {
    PyErr_SetString(PyExc_AssertionError, "Cannot create object");
  }
  return object_;
}

PyObject* PyCelListItemAccessor::PlainValue() {
  ABSL_CHECK(PyGILState_Check());
  FreeThreadingLockGuard lock(mutex_);
  if (plain_object_) {
    return plain_object_;
  }

  ResolveElementLocked();

  plain_object_ =
      CelValueToPyObject(element_value_, env_, arena_, /*plain_value=*/true);
  if (plain_object_ == nullptr && !PyErr_Occurred()) {
    PyErr_SetString(PyExc_AssertionError, "Cannot create object");
  }
  return plain_object_;
}

cel::Value PyCelListItemAccessor::GetCelValue() {
  FreeThreadingLockGuard lock(mutex_);
  ResolveElementLocked();
  return element_value_;
}

std::string PyCelListItemAccessor::ToString() {
  FreeThreadingLockGuard lock(mutex_);
  ResolveElementLocked();
  return element_value_.DebugString();
}

PyCelMapItemAccessor::PyCelMapItemAccessor(
    PyCelMapItemAccessor&& other) noexcept
    : PyCelValue(std::move(other)) {
  FreeThreadingLockGuard lock(other.mutex_);
  key_ = std::move(other.key_);
  element_value_ = std::move(other.element_value_);
  resolved_ = other.resolved_;
}

void PyCelMapItemAccessor::ResolveElementLocked() {
  if (resolved_) {
    return;
  }
  cel::MapValue map = cel_value_.GetMap();
  cel::Value value;
  absl::Status status =
      map.Get(key_, env_->GetDescriptorPool(), env_->GetMessageFactory(),
              arena_->GetArena(), &value);
  if (!status.ok()) {
    element_value_ = cel::ErrorValue::From(status, arena_->GetArena());
    resolved_ = true;
    return;
  }
  if (value.IsUnknown()) {
    ThrowIfError(
        absl::InternalError("Unknown values are not allowed within maps"));
  }
  element_value_ = std::move(value);
  resolved_ = true;
}

PyCelType PyCelMapItemAccessor::Type() {
  FreeThreadingLockGuard lock(mutex_);
  ResolveElementLocked();
  return PyCelType::ForCelValue(element_value_);
}

bool PyCelMapItemAccessor::IsError() {
  FreeThreadingLockGuard lock(mutex_);
  ResolveElementLocked();
  return element_value_.IsError();
}

PyObject* PyCelMapItemAccessor::Value() {
  ABSL_CHECK(PyGILState_Check());
  FreeThreadingLockGuard lock(mutex_);
  if (object_) {
    return object_;
  }

  ResolveElementLocked();

  object_ = CelValueToPyObject(element_value_, env_, arena_,
                               /*plain_value=*/false);
  if (object_ == nullptr && !PyErr_Occurred()) {
    PyErr_SetString(PyExc_AssertionError, "Cannot create object");
  }
  return object_;
}

PyObject* PyCelMapItemAccessor::PlainValue() {
  ABSL_CHECK(PyGILState_Check());
  FreeThreadingLockGuard lock(mutex_);
  if (plain_object_) {
    return plain_object_;
  }

  ResolveElementLocked();

  plain_object_ =
      CelValueToPyObject(element_value_, env_, arena_, /*plain_value=*/true);
  if (plain_object_ == nullptr && !PyErr_Occurred()) {
    PyErr_SetString(PyExc_AssertionError, "Cannot create object");
  }
  return plain_object_;
}

cel::Value PyCelMapItemAccessor::GetCelValue() {
  FreeThreadingLockGuard lock(mutex_);
  ResolveElementLocked();
  return element_value_;
}

std::string PyCelMapItemAccessor::ToString() {
  FreeThreadingLockGuard lock(mutex_);
  ResolveElementLocked();
  return element_value_.DebugString();
}

// This should be called with the GIL held.
PyObject* CelValueToPyObject(const cel::Value& cel_value,
                             const std::shared_ptr<PyCelEnvInternal>& env,
                             const std::shared_ptr<PyCelArena>& arena,
                             bool plain_value) {
  switch (cel_value.kind()) {
    case cel::ValueKind::kNull: {
      Py_INCREF(Py_None);
      return Py_None;
    }
    case cel::ValueKind::kBool: {
      PyObject* py_bool = cel_value.AsBool().value() ? Py_True : Py_False;
      Py_INCREF(py_bool);
      return py_bool;
    }
    case cel::ValueKind::kInt: {
      int64_t value = cel_value.AsInt().value();
      return PyLong_FromLongLong(value);
    }
    case cel::ValueKind::kUint: {
      uint64_t value = cel_value.AsUint().value();
      return PyLong_FromUnsignedLongLong(value);
    }
    case cel::ValueKind::kDouble: {
      double value = cel_value.AsDouble().value();
      return PyFloat_FromDouble(value);
    }
    case cel::ValueKind::kString: {
      std::string value = cel_value.AsString().value().ToString();
      return PyUnicode_FromStringAndSize(value.data(), value.size());
    }
    case cel::ValueKind::kBytes: {
      std::string value = cel_value.AsBytes().value().ToString();
      return PyByteArray_FromStringAndSize(value.data(), value.size());
    }
    case cel::ValueKind::kMessage: {
      cel::MessageValue value = cel_value.AsMessage().value();
      std::string serialized_data;
      if (!value.GetParsed()->SerializePartialToString(&serialized_data)) {
        PyErr_Format(PyExc_RuntimeError, "Cannot serialize message");
        return nullptr;
      }

      return env->GetPyMessageFactory()->FromString(
          std::string(value.GetTypeName()), serialized_data);
    }
    case cel::ValueKind::kList: {
      cel::ListValue list = *cel_value.AsList();
      Py_ssize_t size = *list.Size();
      PyObject* py_list = PyList_New(size);
      if (py_list == nullptr) {
        return nullptr;
      }
      absl::Status status = absl::OkStatus();
      for (Py_ssize_t i = 0; i < size; ++i) {
        PyObject* py_item;
        if (plain_value) {
          absl::StatusOr<cel::Value> item =
              list.Get(i, env->GetDescriptorPool(), env->GetMessageFactory(),
                       arena->GetArena());
          if (!item.ok()) {
            status = item.status();
            break;
          }
          if (item->IsUnknown()) {
            Py_DECREF(py_list);
            PyErr_SetString(PyExc_RuntimeError,
                            "Unknown values are not allowed within lists");
            return nullptr;
          }
          py_item = CelValueToPyObject(*item, env, arena,
                                       /*plain_value=*/true);
        } else {
          py_item = py::cast(PyCelListItemAccessor(list, i, arena, env))
                        .release()
                        .ptr();
        }
        if (py_item == nullptr) {
          Py_DECREF(py_list);
          return nullptr;
        }
        // PyList_SetItem is special in that it "steals" the reference to the
        // item being set, so we must not decref it.
        // https://docs.python.org/3/c-api/list.html#:~:text=int-,pylist_setitem
        PyList_SetItem(py_list, i, py_item);
      }
      if (!status.ok()) {
        Py_DECREF(py_list);
        return CelValueToPyObject(
            cel::ErrorValue::From(status, arena->GetArena()), env, arena,
            /*plain_value=*/plain_value);
      }
      return py_list;
    }
    case cel::ValueKind::kMap: {
      cel::MapValue map = *cel_value.AsMap();
      cel::ListValue key_list;
      absl::Status status =
          map.ListKeys(env->GetDescriptorPool(), env->GetMessageFactory(),
                       arena->GetArena(), &key_list);
      if (!status.ok()) {
        PyErr_Format(PyExc_RuntimeError, "Cannot list keys: %s",
                     status.ToString().c_str());
        return nullptr;
      }

      PyObject* py_map = PyDict_New();
      if (py_map == nullptr) {
        return nullptr;
      }
      Py_ssize_t size = *key_list.Size();
      for (Py_ssize_t i = 0; i < size; ++i) {
        absl::StatusOr<cel::Value> key =
            key_list.Get(i, env->GetDescriptorPool(), env->GetMessageFactory(),
                         arena->GetArena());
        if (!key.ok()) {
          Py_DECREF(py_map);
          PyErr_Format(PyExc_RuntimeError, "Cannot get key: %s",
                       key.status().ToString().c_str());
          return nullptr;
        }
        if (key->IsUnknown()) {
          Py_DECREF(py_map);
          PyErr_SetString(PyExc_RuntimeError,
                          "Unknown values are not allowed within maps");
          return nullptr;
        }

        PyObject* py_key = CelValueToPyObject(*key, env, arena,
                                              /*plain_value=*/true);
        if (py_key == nullptr) {
          Py_DECREF(py_map);
          return nullptr;
        }
        PyObject* py_value;
        if (plain_value) {
          cel::Value element_value;
          absl::Status status =
              map.Get(*key, env->GetDescriptorPool(), env->GetMessageFactory(),
                      arena->GetArena(), &element_value);
          if (!status.ok()) {
            Py_DECREF(py_key);
            Py_DECREF(py_map);
            PyErr_Format(PyExc_RuntimeError, "Cannot get value: %s",
                         status.ToString().c_str());
            return nullptr;
          }
          if (element_value.IsUnknown()) {
            Py_DECREF(py_key);
            Py_DECREF(py_map);
            PyErr_SetString(PyExc_RuntimeError,
                            "Unknown values are not allowed within maps");
            return nullptr;
          }
          py_value = CelValueToPyObject(element_value, env, arena,
                                        /*plain_value=*/true);
        } else {
          py_value = py::cast(PyCelMapItemAccessor(map, *key, arena, env))
                         .release()
                         .ptr();
        }
        if (py_value == nullptr) {
          Py_DECREF(py_key);
          Py_DECREF(py_map);
          return nullptr;
        }
        // In contrast to PyList_SetItem, PyDict_SetItem does not "steal" the
        // reference to the key and value being set, so we must decref them.
        // https://docs.python.org/3/c-api/dict.html#:~:text=int-,pydict_setitem
        int set_status = PyDict_SetItem(py_map, py_key, py_value);
        Py_DECREF(py_key);
        Py_DECREF(py_value);
        if (set_status < 0) {
          Py_DECREF(py_map);
          return nullptr;
        }
      }
      return py_map;
    }
    case cel::ValueKind::kTimestamp: {
      std::optional<cel::TimestampValue> timestamp = cel_value.AsTimestamp();
      if (!timestamp.has_value()) {
        PyErr_Format(PyExc_RuntimeError, "Cannot convert to timestamp");
        return nullptr;
      }
      return py::cast(timestamp->ToTime()).release().ptr();
    }
    case cel::ValueKind::kDuration: {
      std::optional<cel::DurationValue> duration = cel_value.AsDuration();
      if (!duration.has_value()) {
        PyErr_Format(PyExc_RuntimeError, "Cannot convert to duration");
        return nullptr;
      }
      return py::cast(duration->ToDuration()).release().ptr();
    }
    case cel::ValueKind::kError: {
      std::string value = cel_value.AsError()->ToStatus().ToString();
      return PyUnicode_FromStringAndSize(value.data(), value.size());
    }
    case cel::ValueKind::kType: {
      const cel::Type& type = cel_value.AsType()->type();
      return py::cast(PyCelType::FromCelType(type)).release().ptr();
    }
    case cel::ValueKind::kOpaque: {
      if (auto optional_value = cel_value.AsOptional();
          optional_value.has_value()) {
        if (!optional_value->HasValue()) {
          return py::cast(PyCelOptional::None()).release().ptr();
        }
        cel::Value inner_value = optional_value->Value();
        if (inner_value.IsUnknown()) {
          PyErr_SetString(PyExc_RuntimeError,
                          "Unknown values are not allowed within opaques");
          return nullptr;
        }
        if (plain_value) {
          PyObject* py_inner = CelValueToPyObject(inner_value, env, arena,
                                                  /*plain_value=*/true);
          if (py_inner == nullptr) {
            return nullptr;
          }
          py::object inner_obj = py::reinterpret_steal<py::object>(py_inner);
          return py::cast(PyCelOptional::Of(inner_obj)).release().ptr();
        }
        py::object inner_val_obj =
            py::cast(PyCelValue(inner_value, arena, env));
        return py::cast(PyCelOptional::Of(inner_val_obj)).release().ptr();
      }
      PyErr_Format(PyExc_RuntimeError, "Unsupported opaque type: %s",
                   std::string(cel_value.GetOpaque().GetTypeName()).c_str());
      return nullptr;
    }
    case cel::ValueKind::kUnknown: {
      return py::cast(PyCelUnknown(cel_value.GetUnknown(), arena))
          .release()
          .ptr();
    }
    default: {
      PyErr_Format(PyExc_RuntimeError, "Unimplemented type: %d",
                   (int)cel_value.kind());
      return nullptr;
    }
  }
}

static absl::string_view NormalizeTypeName(absl::string_view type_name) {
  // 32-bit wrappers are equivalent to 64-bit.
  if (type_name == "google.protobuf.Int32Value") {
    return cel::IntWrapperType::kName;
  } else if (type_name == "google.protobuf.UInt32Value") {
    return cel::UintWrapperType::kName;
  } else if (type_name == "google.protobuf.FloatValue") {
    return cel::DoubleWrapperType::kName;
  }
  return type_name;
}

static cel::ErrorValue InvalidTypeError(
    PyObject* py_object, absl::FunctionRef<std::string()> context,
    const PyCelType& expected_type, google::protobuf::Arena* arena) {
  PyTypeObject* type = Py_TYPE(py_object);
  return cel::ErrorValue::From(
      absl::InvalidArgumentError(
          absl::StrFormat("Unexpected value type for '%s': %s. (Expected %s)",
                          context(), type->tp_name, expected_type.GetName())),
      arena);
}

static void EnsureDateTimeModuleImported() {
  static absl::once_flag import_py_datetime_once_flag;
  absl::call_once(import_py_datetime_once_flag, []() { PyDateTime_IMPORT; });
}

// Converts a serialized protocol buffer message to a CEL value.
//
// The CEL value of the protocol buffer message or cel::ErrorValue if the
// conversion fails.
static cel::Value ProtoMessageToCelValue(
    absl::string_view message_type_name, PyObject* serialized_bytes,
    const std::shared_ptr<PyCelEnvInternal>& env, google::protobuf::Arena* arena) {
  // The Python GIL is required to safely inspect the serialized_bytes PyObject.
  // The caller retains ownership of serialized_bytes, so the extracted buffer
  // (bytes_ptr and bytes_size) remains valid across GIL release within the
  // lifetime of this function.
  const uint8_t* bytes_ptr =
      reinterpret_cast<const uint8_t*>(PyBytes_AS_STRING(serialized_bytes));
  const Py_ssize_t bytes_size = PyBytes_GET_SIZE(serialized_bytes);

  absl::StatusOr<cel::Value> wrapped_message;
  {
    // Release the GIL before calling into C++ DescriptorPool and MessageFactory
    // to maintain the lock hierarchy (DescriptorPool Mutex -> Python GIL).
    // Any fallback lookups into Python (e.g., via PyDescriptorDatabase)
    // will re-acquire the GIL on demand.
    py::gil_scoped_release gil_release;

    const google::protobuf::Descriptor* descriptor =
        env->GetDescriptorPool()->FindMessageTypeByName(message_type_name);
    if (descriptor == nullptr) {
      wrapped_message = absl::InvalidArgumentError(absl::StrFormat(
          "Descriptor not found for message type '%s'", message_type_name));
    } else {
      const google::protobuf::Message* prototype =
          env->GetMessageFactory()->GetPrototype(descriptor);
      if (prototype == nullptr) {
        wrapped_message = absl::InvalidArgumentError(absl::StrFormat(
            "Prototype not found for message type '%s'", message_type_name));
      } else {
        google::protobuf::Message* message = prototype->New(arena);
        if (message == nullptr) {
          wrapped_message = absl::InternalError(absl::StrFormat(
              "Failed to create new message of type '%s'", message_type_name));
        } else {
          google::protobuf::io::CodedInputStream coded_input_stream(bytes_ptr,
                                                          bytes_size);
          if (!message->MergePartialFromCodedStream(&coded_input_stream)) {
            wrapped_message = absl::InvalidArgumentError(absl::StrFormat(
                "Failed to parse serialized data for type '%s' ",
                message_type_name));
          } else {
            wrapped_message =
                cel::Value::WrapMessage(message, env->GetDescriptorPool(),
                                        env->GetMessageFactory(), arena);
          }
        }
      }
    }
  }

  // The GIL is re-acquired here. Check if protobuf parsing or descriptor
  // lookups raised a Python exception in PyDescriptorDatabase.
  absl::Status status = PyErr_toStatus();
  if (!status.ok()) {
    return cel::ErrorValue::From(status, arena);
  }
  if (!wrapped_message.ok()) {
    return cel::ErrorValue::From(wrapped_message.status(), arena);
  }
  return *wrapped_message;
}

// This should be called with the GIL held.
absl::StatusOr<cel::Value> PyObjectToCelValue(
    PyObject* py_object, const PyCelType& expected_type,
    absl::FunctionRef<std::string()> context,
    const std::shared_ptr<PyCelEnvInternal>& env, google::protobuf::Arena* arena,
    bool bypass_type_check) {
  ABSL_CHECK(PyGILState_Check());
  if (!py_object) {
    return cel::ErrorValue::From(
        absl::InvalidArgumentError(
            absl::StrFormat("Unexpected None value for '%s'. (Expected %s)",
                            context(), expected_type.GetName())),
        arena);
  }

  switch (expected_type.GetKind()) {
    case cel::Kind::kDyn:
    case cel::Kind::kTypeParam: {
      CEL_PYTHON_ASSIGN_OR_RETURN(const PyCelType& type,
                                  PyCelType::ForPyObject(py_object, context));
      return PyObjectToCelValue(py_object, type, context, env, arena,
                                /*bypass_type_check=*/true);
    }
    case cel::Kind::kNull: {
      return cel::NullValue();
    }
    case cel::Kind::kBool: {
      if (py_object == Py_True) {
        return cel::BoolValue(true);
      } else if (py_object == Py_False) {
        return cel::BoolValue(false);
      } else {
        return InvalidTypeError(py_object, context, expected_type, arena);
      }
    }
    case cel::Kind::kInt: {
      if (bypass_type_check || PyNumber_Check(py_object)) {
        int64_t value = PyLong_AsLongLong(py_object);
        if (PyErr_Occurred()) {
          return cel::ErrorValue::From(PyErr_toStatus(), arena);
        }
        return cel::IntValue(value);
      } else {
        return InvalidTypeError(py_object, context, expected_type, arena);
      }
    }
    case cel::Kind::kUint: {
      if (bypass_type_check || PyNumber_Check(py_object)) {
        uint64_t value = PyLong_AsUnsignedLongLong(py_object);
        if (PyErr_Occurred()) {
          return cel::ErrorValue::From(PyErr_toStatus(), arena);
        }
        return cel::UintValue(value);
      } else {
        return InvalidTypeError(py_object, context, expected_type, arena);
      }
    }
    case cel::Kind::kDouble: {
      if (bypass_type_check || PyNumber_Check(py_object)) {
        double value = PyFloat_AsDouble(py_object);
        if (PyErr_Occurred()) {
          return cel::ErrorValue::From(PyErr_toStatus(), arena);
        }
        return cel::DoubleValue(value);
      } else {
        return InvalidTypeError(py_object, context, expected_type, arena);
      }
    }
    case cel::Kind::kString: {
      if (PyUnicode_Check(py_object)) {
        std::string value = PyUnicode_AsUTF8(py_object);
        return cel::StringValue::From(value, arena);
      } else if (PyBytes_Check(py_object)) {
        return cel::StringValue::From(PyBytes_AsString(py_object), arena);
      } else {
        return InvalidTypeError(py_object, context, expected_type, arena);
      }
    }
    case cel::Kind::kBytes: {
      if (PyByteArray_Check(py_object)) {
        Py_ssize_t size = PyByteArray_Size(py_object);
        char* bytes = PyByteArray_AsString(py_object);
        return cel::BytesValue::From(std::string(bytes, size), arena);
      } else if (PyBytes_Check(py_object)) {
        return cel::BytesValue::From(PyBytes_AsString(py_object), arena);
      }
      return InvalidTypeError(py_object, context, expected_type, arena);
    }
    case cel::Kind::kTimestamp: {
      EnsureDateTimeModuleImported();
      if (PyDateTime_Check(py_object)) {
        absl::Time time;
        try {
          time = py::cast<absl::Time>(py_object);
        } catch (const py::cast_error& e) {
          PyErr_Clear();
          return absl::UnknownError(
              absl::StrFormat("Cannot convert %s to absl::Time: %s",
                              PyObjectRepr(py_object), e.what()));
        }
        absl::StatusOr<cel::TimestampValue> timestamp_value =
            cel::SafeTimestampValue(time);
        if (!timestamp_value.ok()) {
          return cel::ErrorValue::From(timestamp_value.status(), arena);
        }
        return *timestamp_value;
      } else if (std::string_view(Py_TYPE(py_object)->tp_name) == "Timestamp") {
        PyObject* py_seconds = nullptr;
        PyObject* py_nanos = nullptr;
        int64_t seconds;
        int32_t nanos;
        bool ok = true;
        py_seconds = PyObject_GetAttrString(py_object, "seconds");
        if (PyErr_Occurred() || !PyLong_Check(py_seconds)) {
          ok = false;
        } else {
          seconds = PyLong_AsLongLong(py_seconds);
          if (PyErr_Occurred()) {
            ok = false;
          } else {
            py_nanos = PyObject_GetAttrString(py_object, "nanos");
            if (PyErr_Occurred() || !PyLong_Check(py_nanos)) {
              ok = false;
            } else {
              nanos = PyLong_AsLongLong(py_nanos);
              if (PyErr_Occurred()) {
                ok = false;
              }
            }
          }
        }
        Py_XDECREF(py_seconds);
        Py_XDECREF(py_nanos);
        if (!ok) {
          PyErr_Clear();
          return absl::UnknownError(
              absl::StrFormat("Cannot convert %s to cel.Type.TIMESTAMP",
                              PyObjectRepr(py_object)));
        }
        absl::Time time =
            absl::FromUnixSeconds(seconds) + absl::Nanoseconds(nanos);
        absl::StatusOr<cel::TimestampValue> timestamp_value =
            cel::SafeTimestampValue(time);
        if (!timestamp_value.ok()) {
          return cel::ErrorValue::From(timestamp_value.status(), arena);
        }
        return *timestamp_value;
      } else {
        return InvalidTypeError(py_object, context, expected_type, arena);
      }
    }
    case cel::Kind::kDuration: {
      EnsureDateTimeModuleImported();
      if (PyDelta_Check(py_object)) {
        absl::Duration duration;
        try {
          duration = py::cast<absl::Duration>(py_object);
        } catch (const py::cast_error& e) {
          PyErr_Clear();
          return absl::UnknownError(
              absl::StrFormat("Cannot convert %s to absl::Duration: %s",
                              PyObjectRepr(py_object), e.what()));
        }
        absl::StatusOr<cel::DurationValue> duration_value =
            cel::SafeDurationValue(duration);
        if (!duration_value.ok()) {
          return cel::ErrorValue::From(duration_value.status(), arena);
        }
        return *duration_value;
      } else if (std::string_view(Py_TYPE(py_object)->tp_name) == "Duration") {
        PyObject* py_seconds = nullptr;
        PyObject* py_nanos = nullptr;
        int64_t seconds;
        int32_t nanos;
        bool ok = true;
        py_seconds = PyObject_GetAttrString(py_object, "seconds");
        if (PyErr_Occurred() || !PyLong_Check(py_seconds)) {
          ok = false;
        } else {
          seconds = PyLong_AsLongLong(py_seconds);
          if (PyErr_Occurred()) {
            ok = false;
          } else {
            py_nanos = PyObject_GetAttrString(py_object, "nanos");
            if (PyErr_Occurred() || !PyLong_Check(py_nanos)) {
              ok = false;
            } else {
              nanos = PyLong_AsLongLong(py_nanos);
              if (PyErr_Occurred()) {
                ok = false;
              }
            }
          }
        }
        Py_XDECREF(py_seconds);
        Py_XDECREF(py_nanos);
        if (!ok) {
          PyErr_Clear();
          return absl::UnknownError(absl::StrFormat(
              "Cannot convert %s to absl::Duration", PyObjectRepr(py_object)));
        }
        absl::Duration duration =
            absl::Seconds(seconds) + absl::Nanoseconds(nanos);
        absl::StatusOr<cel::DurationValue> duration_value =
            cel::SafeDurationValue(duration);
        if (!duration_value.ok()) {
          return cel::ErrorValue::From(duration_value.status(), arena);
        }
        return *duration_value;
      } else {
        return InvalidTypeError(py_object, context, expected_type, arena);
      }
    }
    case cel::Kind::kMessage: {
      CEL_PYTHON_ASSIGN_OR_RETURN(const PyCelType& type,
                                  PyCelType::ForPyObject(py_object, context));
      if (!bypass_type_check && type.GetName() != expected_type.GetName() &&
          NormalizeTypeName(type.GetName()) !=
              NormalizeTypeName(expected_type.GetName())) {
        return InvalidTypeError(py_object, context, expected_type, arena);
      }

      PyObject* serialized_bytes =
          PyObject_CallMethod(py_object, "SerializePartialToString", "");
      if (!serialized_bytes) {
        PyErr_Clear();
        return cel::ErrorValue::From(PyErr_toStatus(), arena);
      }

      if (!PyBytes_Check(serialized_bytes)) {
        Py_DECREF(serialized_bytes);
        // Expected SerializePartialToString to return bytes.
        return InvalidTypeError(py_object, context, expected_type, arena);
      }

      cel::Value value =
          ProtoMessageToCelValue(type.ToString(), serialized_bytes, env, arena);
      Py_DECREF(serialized_bytes);
      return value;
    }
    case cel::Kind::kList: {
      if (PyList_Check(py_object)) {
        const PyCelType& element_type = expected_type.GetParam(0);
        Py_ssize_t size = PyList_Size(py_object);
        auto builder = cel::NewListValueBuilder(arena);
        for (int i = 0; i < size; ++i) {
          PyObject* item = PyList_GetItem(py_object, i);
          // Note: PyList_GetItem returns a borrowed reference, so we shouldn't
          // DECREF it.
          CEL_PYTHON_ASSIGN_OR_RETURN(cel::Value converted_value,
                                      PyObjectToCelValue(
                                          item, element_type,
                                          [context, i]() {
                                            return absl::StrFormat(
                                                "%s[%d]", context(), i);
                                          },
                                          env, arena));
          CEL_PYTHON_RETURN_IF_ERROR(builder->Add(converted_value));
        }
        return std::move(*builder).Build();
      } else {
        CEL_PYTHON_ASSIGN_OR_RETURN(const PyCelType& object_type,
                                    PyCelType::ForPyObject(py_object, context));
        if (object_type.IsMessage() &&
            object_type.GetName() == "google.protobuf.ListValue") {
          return PyObjectToCelValue(py_object, object_type, context, env, arena,
                                    /*bypass_type_check=*/true);
        }
      }
      return InvalidTypeError(py_object, context, expected_type, arena);
    }
    case cel::Kind::kMap: {
      if (PyDict_Check(py_object)) {
        const PyCelType& key_type = expected_type.GetParam(0);
        const PyCelType& value_type = expected_type.GetParam(1);
        PyObject *key, *value;
        Py_ssize_t pos = 0;
        auto builder = cel::NewMapValueBuilder(arena);
        while (PyDict_Next(py_object, &pos, &key, &value)) {
          // Note: PyDict_Next returns borrowed references, so we shouldn't
          // DECREF them.
          CEL_PYTHON_ASSIGN_OR_RETURN(cel::Value converted_key,
                                      PyObjectToCelValue(
                                          key, key_type,
                                          [context, key]() {
                                            return absl::StrFormat(
                                                "%s[%s]", context(),
                                                PyObjectRepr(key));
                                          },
                                          env, arena));

          CEL_PYTHON_ASSIGN_OR_RETURN(cel::Value converted_value,
                                      PyObjectToCelValue(
                                          value, value_type,
                                          [context, key, value]() {
                                            return absl::StrFormat(
                                                "%s[%s] -> %s", context(),
                                                PyObjectRepr(key),
                                                PyObjectRepr(value));
                                          },
                                          env, arena));
          CEL_PYTHON_RETURN_IF_ERROR(
              builder->Put(converted_key, converted_value));
        }
        return std::move(*builder).Build();
      } else {
        CEL_PYTHON_ASSIGN_OR_RETURN(const PyCelType& object_type,
                                    PyCelType::ForPyObject(py_object, context));
        if (object_type.IsMessage() &&
            object_type.GetName() == "google.protobuf.Struct") {
          return PyObjectToCelValue(py_object, object_type, context, env, arena,
                                    /*bypass_type_check=*/true);
        }
      }
      return InvalidTypeError(py_object, context, expected_type, arena);
    }
    case cel::Kind::kType: {
      if (py::isinstance<PyCelType>(py::handle(py_object))) {
        // Copy PyCelType while holding the GIL so it remains self-contained
        // across GIL release.
        PyCelType py_type = py::cast<const PyCelType&>(py_object);
        absl::StatusOr<cel::Type> cel_type;
        {
          // Release the GIL before calling into C++ DescriptorPool to maintain
          // the lock hierarchy (DescriptorPool Mutex -> Python GIL).
          // PyCelType::ToCelType may resolve message types via DescriptorPool,
          // which on a cache miss calls back into Python via
          // PyDescriptorDatabase (re-acquiring the GIL on demand).
          py::gil_scoped_release gil_release;
          cel_type =
              PyCelType::ToCelType(py_type, arena, *env->GetDescriptorPool());
        }
        // The GIL is re-acquired here. Check if descriptor lookups raised a
        // Python exception in PyDescriptorDatabase.
        CEL_PYTHON_RETURN_IF_ERROR(PyErr_toStatus());
        CEL_PYTHON_RETURN_IF_ERROR(cel_type.status());
        return cel::TypeValue(*cel_type);
      }
      return InvalidTypeError(py_object, context, expected_type, arena);
    }
    case cel::Kind::kOpaque: {
      if (expected_type.IsOptional()) {
        if (!py::isinstance<PyCelOptional>(py::handle(py_object))) {
          return InvalidTypeError(py_object, context, expected_type, arena);
        }
        const PyCelOptional& py_opt =
            py::handle(py_object).cast<const PyCelOptional&>();
        if (!py_opt.HasValue()) {
          return cel::OptionalValue::None();
        }
        const PyCelType& element_type = expected_type.GetParamCount() > 0
                                            ? expected_type.GetParam(0)
                                            : PyCelType::Dyn();
        CEL_PYTHON_ASSIGN_OR_RETURN(cel::Value converted_value,
                                    PyObjectToCelValue(
                                        py_opt.RawValue(), element_type,
                                        [context]() {
                                          return absl::StrFormat("%s.value()",
                                                                 context());
                                        },
                                        env, arena));
        if (converted_value.IsError()) {
          return converted_value;
        }
        return cel::OptionalValue::Of(std::move(converted_value), arena);
      }
      return absl::UnimplementedError(absl::StrFormat(
          "Unimplemented opaque type: %s", expected_type.GetName()));
    }
    default: {
      return absl::UnimplementedError(
          absl::StrFormat("Unimplemented type: %d", expected_type.GetKind()));
    }
  }
}

}  // namespace cel_python
