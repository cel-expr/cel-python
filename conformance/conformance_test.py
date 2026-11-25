# Copyright 2025 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Conformance tests for cel-python."""

import datetime
import os
import re
import sys
from typing import Any
import unittest

from google.protobuf import descriptor_pool
from google.protobuf import message_factory
from google.protobuf import text_format

from cel.expr import checked_pb2 as checked_pb
from cel.expr import value_pb2 as value_pb
from absl.testing import absltest
from python.runfiles import runfiles
from cel_expr_python import cel
from cel_expr_python.ext import ext_bindings
from cel_expr_python.ext import ext_encoders
from cel_expr_python.ext import ext_lists
from cel_expr_python.ext import ext_math
from cel_expr_python.ext import ext_optional
from cel_expr_python.ext import ext_proto
from cel_expr_python.ext import ext_strings
from cel.expr.conformance.proto2 import test_all_types_extensions_pb2 as test_all_types_extensions_proto2  # pylint: disable=unused-import
from cel.expr.conformance.proto2 import test_all_types_pb2 as test_all_types_proto2  # pylint: disable=unused-import
from cel.expr.conformance.proto3 import test_all_types_pb2 as test_all_types_proto3  # pylint: disable=unused-import
from cel.expr.conformance.test import simple_pb2 as simple_pb


class ConformanceTestSuite(unittest.TestSuite):

  SKIP_TESTS = [
      # TODO(b/452657003): add support for extension functions in Python.
      "type_deduction/functions/function_result_type",
      "type_deduction/type_parameters/multiple_parameters_generality",
      "type_deduction/type_parameters/multiple_parameters_generality_2",
      "type_deduction/type_parameters/multiple_parameters_parameterized_ovl",
      "type_deduction/type_parameters/multiple_parameters_parameterized_ovl_2",
      "type_deduction/flexible_type_parameter_assignment/unconstrained_type_var_as_dyn",
      "type_deduction/type_parameters_in_type_type/type_param_in_type_type_int",
      "type_deduction/type_parameters_in_type_type/type_param_in_type_type_string",
      "type_deduction/type_parameters_in_type_type/composite_type_param_in_type_type",
      "type_deduction/type_parameters_in_type_type/nested_type_param_in_type_type",
      "type_deduction/dyn_type_parameter_unification/type_param_in_type_type_dyn_arg",
      # TODO(b/519683720): Python conformance harness does not support
      # validating a deduced type of dyn.
      "type_deduction/any/any_optional_or_value",
      "type_deduction/any/any_ternary_mixed_int",
      "type_deduction/any/any_ternary_mixed_int_reverse",
      "type_deduction/dyn_type_parameter_unification/dyn_optional_nested_optflatmap_or_value",
      "type_deduction/dyn_type_parameter_unification/dyn_optional_nested_or_value_index",
      "type_deduction/dyn_type_parameter_unification/dyn_optional_none_optmap_or_value",
      "type_deduction/dyn_type_parameter_unification/dyn_optional_of_optflatmap_or_value",
      "type_deduction/dyn_type_parameter_unification/dyn_optional_of_optmap_or_value",
      "type_deduction/dyn_type_parameter_unification/dyn_optional_or_value",
      "type_deduction/dyn_type_parameter_unification/dyn_optional_or_value_map_index",
      "type_deduction/dyn_type_parameter_unification/dyn_optional_or_value_optional_index",
      "type_deduction/dyn_type_parameter_unification/dyn_optional_value",
      # TODO(b/519683720): Python conformance harness does not map
      # well_known: ANY in _convert_type.
      "type_deduction/any/any_list_homogeneous",
      # TODO(b/178627883): Strong typing support for enums not implemented.
      "enums/strong_proto2/.*",
      "enums/strong_proto3/.*",
      # TODO(b/173160413): Parse-only qualified variable lookup "x.y"
      # with binding "x.y" or "y" within container "x" fails
      "fields/qualified_identifier_resolution/qualified_identifier_resolution_unchecked",
      "fields/qualified_identifier_resolution/map_value_repeat_key_heterogeneous",
      "namespace/namespace/self_eval_container_lookup_unchecked",
      # Recent changes
      "proto2/set_null/repeated_field_timestamp_null_pruned",
      "proto2/set_null/repeated_field_duration_null_pruned",
      "proto2/set_null/repeated_field_wrapper_null_pruned",
      "proto2/set_null/map_timestamp_null_pruned",
      "proto2/set_null/map_duration_null_pruned",
      "proto2/set_null/map_wrapper_null_pruned",
      "proto3/set_null/repeated_field_timestamp_null_pruned",
      "proto3/set_null/repeated_field_duration_null_pruned",
      "proto3/set_null/repeated_field_wrapper_null_pruned",
      "proto3/set_null/map_timestamp_null_pruned",
      "proto3/set_null/map_duration_null_pruned",
      "proto3/set_null/map_wrapper_null_pruned",
      # Skip until duration/timestamp range and proto wrapper validation is updated for spec parity.
      "timestamps/timestamp_arithmetic/add_duration_to_duration_max",
      "timestamps/timestamp_arithmetic/subtract_duration_from_duration_min",
      "timestamps/timestamp_arithmetic/subtract_max_duration_from_max_time",
      "timestamps/timestamp_range/sub_time_duration_over",
      "timestamps/timestamp_range/sub_time_duration_under",
      # TODO(b/581943737): These depend on legacy US/ timezones, which are
      # incompletely supported in our test environment.
      "timestamps/timestamp_selectors_tz/getDayOfMonth_name_pos",
      "timestamps/timestamp_selectors_tz/getDayOfYear",
      "wrappers/duration/nanos_over",
      "wrappers/duration/nanos_under",
      "wrappers/duration/negative_seconds_positive_nanos",
      "wrappers/duration/positive_seconds_negative_nanos",
      "wrappers/duration/seconds_over",
      "wrappers/duration/seconds_under",
      "wrappers/timestamp/nanos_over",
      "wrappers/timestamp/nanos_under",
      "wrappers/timestamp/negative_seconds_negative_nanos",
      "wrappers/timestamp/seconds_over",
      "wrappers/timestamp/seconds_under",
  ]

  if sys.platform == "win32":
    # TODO(b/507568865): These tests depend on configuring a timezone database
    # which isn't available in our windows test environment.
    SKIP_TESTS.append("timestamps/timestamp_selectors_tz/.*")

  if sys.platform == "darwin":
    # TODO(b/516948297): Skip double to string precision mismatch on macOS
    # due to platform double formatting differences
    SKIP_TESTS.append("conversions/string/double_hard")

  def __init__(self):
    super().__init__(self)
    self._load_tests()

  def _load_tests(self):
    """Loads all tests from a collection of test files.

    Test files are structured as follows:
    - testdata/
      - file1.textproto
        - section1/
          - test1.textproto
          - test2.textproto
        - section2/
          - test1.textproto
          - test2.textproto
      - file2.textproto
        ....
    This function names tests as "file_name/section_name/test_name", and adds
    them to the test suite.
    """
    testfiles = self._all_test_files()

    for testfile in testfiles:
      with open(testfile, "rb", encoding=None, errors=None) as data_file:
        data = data_file.read()
      test_file = simple_pb.SimpleTestFile()
      text_format.Parse(data, test_file)
      for section in test_file.section:
        for test in section.test:
          file_name = testfile[testfile.rfind("/") + 1 :].removesuffix(
              ".textproto"
          )
          test_name = file_name + "/" + section.name + "/" + test.name
          should_skip = any(
              re.search(pattern, test_name) for pattern in self.SKIP_TESTS
          )
          if not should_skip:
            self.addTest(ConformanceTest(test_name, test))

  def _all_test_files(self) -> list[str]:
    r = runfiles.Create()
    test_files = []
    env_test_files = os.environ.get("TEST_FILES")
    if env_test_files:
      for f in env_test_files.split(","):
        location = r.Rlocation(f)
        if location:
          test_files.append(location)
        else:
          raise ValueError(f"Could not resolve path: {f}")

    return sorted(test_files)


class ConformanceTest(absltest.TestCase):

  EXTENSIONS_PER_TESTFILE = {
      "bindings_ext": [ext_bindings.ExtBindings()],
      "encoders_ext": [ext_encoders.ExtEncoders()],
      "lists_ext": [ext_lists.ExtLists()],
      "math_ext": [ext_math.ExtMath()],
      "optionals": [ext_optional.ExtOptional()],
      "proto2_ext": [ext_proto.ExtProto()],
      "string_ext": [ext_strings.ExtStrings()],
      "type_deduction": [ext_optional.ExtOptional()],
  }

  def __init__(self, test_name: str, simple_test: simple_pb.SimpleTest):
    self.descriptor_pool = descriptor_pool.Default()

    def _function():
      self._run_conformance_test(simple_test)

    setattr(self, test_name, _function)
    super().__init__(test_name)

  def _run_conformance_test(self, simple_test: simple_pb.SimpleTest):
    decls: dict[str, cel.Type] = {}
    values: dict[str, Any] = {}
    for decl in simple_test.type_env:
      if decl.ident.HasField("type"):
        decls[decl.name] = self._convert_type(decl.ident.type)
      else:
        self.fail("Unsupported declaration type: " + str(decl))

    extensions: list[cel.CelExtensionBase] = []
    for key, value in self.EXTENSIONS_PER_TESTFILE.items():
      if self._testMethodName.find(key) != -1:
        extensions = value  # pyrefly: ignore[bad-assignment]
        break

    self.env = cel.NewEnv(
        self.descriptor_pool,
        variables=decls,
        extensions=extensions,
        container=simple_test.container,
    )
    try:
      compiled_expr: cel.Expression = self.env.compile(
          simple_test.expr, disable_check=simple_test.disable_check
      )
    except Exception as e:  # pylint: disable=broad-except
      # print("EXCEPTION: " + str(e))
      if simple_test.HasField("eval_error"):
        # Error messages in C++ are not the same as those in the conformance
        # tests, so we cannot verify the error message.
        return
      else:
        raise e

    if simple_test.typed_result.HasField("deduced_type"):
      self.assertType(
          compiled_expr.return_type(), simple_test.typed_result.deduced_type
      )

    if simple_test.check_only:
      return

    for key, value in simple_test.bindings.items():
      values[key] = self._convert_value(value.value)

    act: cel.Activation = self.env.Activation(values)
    try:
      res: cel.Value = compiled_expr.eval(act)
    except Exception as e:  # pylint: disable=broad-except
      if simple_test.HasField("eval_error"):
        # Error messages in C++ are not the same as those in the conformance
        # tests, so we cannot verify the error message.
        return
      else:
        raise e
    self.assertEvalResult(res, simple_test)

  def assertEvalResult(
      self, result: cel.Value, simple_test: simple_pb.SimpleTest
  ):
    if simple_test.HasField("value"):
      self.assertValue(result, simple_test.value)
    elif simple_test.HasField("eval_error"):
      if len(simple_test.eval_error.errors) > 1:
        self.fail(
            "Multiple errors not supported: " + str(simple_test.eval_error)
        )
      self.assertEqual(result.type(), cel.Type.ERROR)
      # At this point, error messages from the C++ side are not the same as
      # those in the conformance tests.
      # self.assertIn(
      #       simple_test.eval_error.errors[0].message, result.value())
    elif simple_test.HasField("typed_result"):
      self.assertValue(result, simple_test.typed_result.result)
    else:
      self.assertEqual(result.value(), True)

  def _convert_primitive_type(
      self, primitive: checked_pb.Type.PrimitiveType
  ) -> cel.Type:
    if primitive == checked_pb.Type.PrimitiveType.BOOL:
      return cel.Type.BOOL
    elif primitive == checked_pb.Type.PrimitiveType.INT64:
      return cel.Type.INT
    elif primitive == checked_pb.Type.PrimitiveType.UINT64:
      return cel.Type.UINT
    elif primitive == checked_pb.Type.PrimitiveType.DOUBLE:
      return cel.Type.DOUBLE
    elif primitive == checked_pb.Type.PrimitiveType.STRING:
      return cel.Type.STRING
    elif primitive == checked_pb.Type.PrimitiveType.BYTES:
      return cel.Type.BYTES
    else:
      self.fail("Unsupported primitive type: " + str(primitive))

  def _convert_type(self, tp: checked_pb.Type) -> cel.Type:
    kind: str | None = tp.WhichOneof("type_kind")
    if kind == "dyn":
      return cel.Type.DYN
    elif kind == "null":
      return cel.Type.NULL
    elif kind == "primitive":
      return self._convert_primitive_type(tp.primitive)
    elif kind == "wrapper":
      return self._convert_primitive_type(tp.wrapper)
    elif kind == "message_type":
      return cel.Type(tp.message_type)
    elif kind == "list_type":
      return cel.Type.List(self._convert_type(tp.list_type.elem_type))
    elif kind == "map_type":
      return cel.Type.Map(
          self._convert_type(tp.map_type.key_type),
          self._convert_type(tp.map_type.value_type),
      )
    elif kind == "abstract_type":
      return cel.Type.AbstractType(
          tp.abstract_type.name,
          [
              self._convert_type(param)
              for param in tp.abstract_type.parameter_types
          ],
      )
    elif kind == "type":
      # An unset type parameter denotes the unparameterized `type`.
      if tp.type.WhichOneof("type_kind") is None:
        return cel.Type.TYPE
      return cel.Type.Type(self._convert_type(tp.type))
    else:
      self.fail("Unsupported type: " + str(tp))

  def _convert_value(self, value: value_pb.Value) -> Any:
    if value.HasField("null_value"):
      return None
    elif value.HasField("bool_value"):
      return value.bool_value
    elif value.HasField("int64_value"):
      return value.int64_value
    elif value.HasField("uint64_value"):
      return value.uint64_value
    elif value.HasField("double_value"):
      return value.double_value
    elif value.HasField("string_value"):
      return value.string_value
    elif value.HasField("bytes_value"):
      return value.bytes_value
    elif value.HasField("object_value"):
      desc = self.descriptor_pool.FindMessageTypeByName(
          value.object_value.TypeName()
      )
      proto = message_factory.GetMessageClass(desc)()
      value.object_value.Unpack(proto)
      return proto
    elif value.HasField("list_value"):
      return [self._convert_value(v) for v in value.list_value.values]
    elif value.HasField("map_value"):
      return {
          self._convert_value(e.key): self._convert_value(e.value)
          for e in value.map_value.entries
      }
    elif value.HasField("enum_value"):
      return value.enum_value
    else:
      self.fail("Unsupported value type: " + str(value))

  def _type_by_name(self, type_name: str) -> cel.Type:
    if type_name == "dyn":
      return cel.Type.DYN
    elif type_name == "null_type":
      return cel.Type.NULL
    elif type_name == "bool":
      return cel.Type.BOOL
    elif type_name == "int":
      return cel.Type.INT
    elif type_name == "uint":
      return cel.Type.UINT
    elif type_name == "double":
      return cel.Type.DOUBLE
    elif type_name == "string":
      return cel.Type.STRING
    elif type_name == "bytes":
      return cel.Type.BYTES
    elif type_name == "list":
      return cel.Type.LIST
    elif type_name == "map":
      return cel.Type.MAP
    elif type_name == "timestamp" or type_name == "google.protobuf.Timestamp":
      return cel.Type.TIMESTAMP
    elif type_name == "duration" or type_name == "google.protobuf.Duration":
      return cel.Type.DURATION
    elif type_name == "type":
      return cel.Type.TYPE
    else:
      desc = self.descriptor_pool.FindMessageTypeByName(type_name)
      if desc is not None:
        return cel.Type(type_name)
      desc = self.descriptor_pool.FindEnumTypeByName(type_name)
      if desc is not None:
        return cel.Type(type_name)
      else:
        self.fail("Unsupported type: " + str(type_name))

  def assertValue(self, result: cel.Value, expected_value: value_pb.Value):
    if expected_value.HasField("null_value"):
      self.assertIsNone(result.value())
    elif expected_value.HasField("bool_value"):
      self.assertEqual(result.value(), expected_value.bool_value)
    elif expected_value.HasField("int64_value"):
      self.assertEqual(result.value(), expected_value.int64_value)
    elif expected_value.HasField("uint64_value"):
      self.assertEqual(result.value(), expected_value.uint64_value)
    elif expected_value.HasField("double_value"):
      self.assertEqual(result.value(), expected_value.double_value)
    elif expected_value.HasField("string_value"):
      self.assertEqual(result.value(), expected_value.string_value)
    elif expected_value.HasField("bytes_value"):
      self.assertEqual(result.value(), expected_value.bytes_value)
    elif expected_value.HasField("list_value"):
      actual = result.value()
      expected = expected_value.list_value
      self.assertLen(actual, len(expected.values))
      for i, actual_value in enumerate(actual):
        self.assertValue(actual_value, expected.values[i])
    elif expected_value.HasField("map_value"):
      actual = result.value()
      expected = expected_value.map_value
      self.assertLen(actual, len(expected.entries))
      for entry in expected.entries:
        actual_value = actual[self._convert_value(entry.key)]
        self.assertValue(actual_value, entry.value)
    elif expected_value.HasField("object_value"):
      desc = self.descriptor_pool.FindMessageTypeByName(
          expected_value.object_value.TypeName()
      )
      proto = message_factory.GetMessageClass(desc)()
      expected_value.object_value.Unpack(proto)
      if proto.DESCRIPTOR.full_name == "google.protobuf.Duration":
        self.assertEqual(result.value(), proto.ToTimedelta())
      elif proto.DESCRIPTOR.full_name == "google.protobuf.Timestamp":
        self.assertEqual(
            result.value(),
            proto.ToDatetime().replace(tzinfo=datetime.timezone.utc),
        )
    elif expected_value.HasField("type_value"):
      self.assertEqual(result.type(), cel.Type.TYPE)
      self.assertEqual(
          result.value(), self._type_by_name(expected_value.type_value)
      )
    elif expected_value.HasField("enum_value"):
      self.assertEqual(result.value(), expected_value.enum_value.value)
    else:
      self.fail("Unsupported value type: " + str(expected_value))

  def assertPrimitiveType(
      self,
      result_type: cel.Type,
      expected_primitive: checked_pb.Type.PrimitiveType,
  ):
    if expected_primitive == checked_pb.Type.PrimitiveType.BOOL:
      self.assertEqual(result_type, cel.Type.BOOL)
    elif expected_primitive == checked_pb.Type.PrimitiveType.INT64:
      self.assertEqual(result_type, cel.Type.INT)
    elif expected_primitive == checked_pb.Type.PrimitiveType.UINT64:
      self.assertEqual(result_type, cel.Type.UINT)
    elif expected_primitive == checked_pb.Type.PrimitiveType.DOUBLE:
      self.assertEqual(result_type, cel.Type.DOUBLE)
    elif expected_primitive == checked_pb.Type.PrimitiveType.STRING:
      self.assertEqual(result_type, cel.Type.STRING)
    elif expected_primitive == checked_pb.Type.PrimitiveType.BYTES:
      self.assertEqual(result_type, cel.Type.BYTES)
    else:
      self.fail(
          "Unsupported primitive type validation " + str(expected_primitive)
      )

  def assertType(self, result_type: cel.Type, expected_type: checked_pb.Type):
    kind = expected_type.WhichOneof("type_kind")
    if kind == "primitive":
      self.assertPrimitiveType(result_type, expected_type.primitive)
    elif kind == "wrapper":
      self.assertPrimitiveType(result_type, expected_type.wrapper)
    elif kind == "null":
      self.assertEqual(result_type, cel.Type.NULL)
    elif kind == "list_type":
      self.assertEqual(
          result_type,
          cel.Type.List(self._convert_type(expected_type.list_type.elem_type)),
      )
    elif kind == "map_type":
      self.assertEqual(
          result_type,
          cel.Type.Map(
              self._convert_type(expected_type.map_type.key_type),
              self._convert_type(expected_type.map_type.value_type),
          ),
      )
    elif kind == "message_type":
      self.assertEqual(result_type, cel.Type(expected_type.message_type))
    elif kind == "well_known":
      if expected_type.well_known == checked_pb.Type.WellKnownType.TIMESTAMP:
        self.assertEqual(result_type, cel.Type.TIMESTAMP)
      elif expected_type.well_known == checked_pb.Type.WellKnownType.DURATION:
        self.assertEqual(result_type, cel.Type.DURATION)
    elif kind == "abstract_type":
      self.assertEqual(
          result_type,
          cel.Type.AbstractType(
              expected_type.abstract_type.name,
              [
                  self._convert_type(param)
                  for param in expected_type.abstract_type.parameter_types
              ],
          ),
      )
    elif kind == "type":
      self.assertEqual(result_type, self._convert_type(expected_type))
    else:
      self.fail("Unsupported type validation: " + str(expected_type))


if __name__ == "__main__":
  absltest.main(defaultTest="ConformanceTestSuite")
