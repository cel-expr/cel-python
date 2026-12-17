# Copyright 2026 Google LLC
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

"""Env conformance tests for cel-python."""

from collections.abc import Sequence
import datetime
import math
import os
from typing import Any
import unittest

from google.protobuf import descriptor_pool
from google.protobuf import message_factory
from google.protobuf import text_format
import yaml

from cel.expr import checked_pb2 as checked_pb
from cel.expr import eval_pb2 as eval_pb
from cel.expr import value_pb2 as value_pb
from google.protobuf import any_pb2 as any_pb
from google.protobuf import duration_pb2 as duration_pb  # pylint: disable=unused-import
from google.protobuf import timestamp_pb2 as timestamp_pb  # pylint: disable=unused-import
from absl.testing import absltest
from python.runfiles import runfiles
from cel.expr.conformance.proto2 import test_all_types_pb2 as test_all_types_proto2  # pylint: disable=unused-import
from cel.expr.conformance.proto3 import test_all_types_pb2 as test_all_types_proto3  # pylint: disable=unused-import
from cel.expr.conformance.test import suite_pb2 as expr_suite_pb
from cel.expr.conformance.test.env import suite_pb2 as env_suite_pb
from cel_expr_python import cel

_MAX_YAML_RECURSION_DEPTH = 100
_YAML_FLOAT_TAG = "tag:yaml.org,2002:float"
_YAML_INT_TAG = "tag:yaml.org,2002:int"
_YAML_SPECIAL_FLOATS = frozenset({".nan", ".inf", "+.inf", "-.inf"})


def _should_skip_test(tests_to_skip: Sequence[str], name: str) -> bool:
  for test_to_skip in tests_to_skip:
    if name == test_to_skip or name.startswith(test_to_skip + "/"):
      return True
  return False


def _yaml_node_type_name(node: yaml.Node | None) -> str:
  if node is None:
    return "null"
  if isinstance(node, yaml.ScalarNode):
    if node.tag == "tag:yaml.org,2002:null" and node.style is None:
      return "null"
    return "scalar"
  if isinstance(node, yaml.SequenceNode):
    return "sequence"
  if isinstance(node, yaml.MappingNode):
    return "map"
  return "unknown"


def _is_float_candidate_scalar(node: yaml.ScalarNode) -> bool:
  return node.style is None and node.tag in (_YAML_FLOAT_TAG, _YAML_INT_TAG)


def _looks_like_yaml_float(s: str) -> bool:
  if s.lower() in _YAML_SPECIAL_FLOATS:
    return True
  return any(c in s for c in ".eE")


def _parse_yaml_float(s: str) -> float | None:
  if not s:
    return None
  lower = s.lower()
  if lower == ".nan":
    return float("nan")
  if lower in (".inf", "+.inf"):
    return float("inf")
  if lower == "-.inf":
    return float("-inf")
  unsigned_s = s[1:] if s[0] in "+-" else s
  if not unsigned_s or (unsigned_s[0] != "." and not unsigned_s[0].isdigit()):
    return None
  if unsigned_s.lower().startswith("0x"):
    return None
  try:
    val = float(s)
  except ValueError:
    return None
  if not math.isfinite(val):
    return None
  return val


def _yaml_scalars_equal(
    actual: yaml.ScalarNode, expected: yaml.ScalarNode
) -> bool:
  if actual.value == expected.value and actual.tag == expected.tag:
    return True
  if not _is_float_candidate_scalar(actual) or not _is_float_candidate_scalar(
      expected
  ):
    return False
  if not _looks_like_yaml_float(actual.value) and not _looks_like_yaml_float(
      expected.value
  ):
    return False
  actual_val = _parse_yaml_float(actual.value)
  expected_val = _parse_yaml_float(expected.value)
  if actual_val is None or expected_val is None:
    return False
  if math.isnan(actual_val) and math.isnan(expected_val):
    return True
  return actual_val == expected_val


def _build_yaml_map(
    node: yaml.MappingNode, path: str, label: str
) -> tuple[dict[str, yaml.Node] | None, str]:
  result: dict[str, yaml.Node] = {}
  for key_node, val_node in node.value:
    if not isinstance(key_node, yaml.ScalarNode):
      return (
          None,
          (
              f"at {path}: unsupported non-scalar map key in {label} YAML"
              f" (type: {_yaml_node_type_name(key_node)})"
          ),
      )
    if key_node.value in result:
      return (
          None,
          f'at {path}: duplicate key "{key_node.value}" in {label} YAML',
      )
    result[key_node.value] = val_node
  return result, ""


def _yaml_nodes_equal(
    actual: yaml.Node | None,
    expected: yaml.Node | None,
    path: str = "$",
    depth: int = 0,
) -> tuple[bool, str]:
  if depth > _MAX_YAML_RECURSION_DEPTH:
    return (
        False,
        (
            f"at {path}: exceeded maximum nesting depth"
            f" ({_MAX_YAML_RECURSION_DEPTH})"
        ),
    )

  actual_type = _yaml_node_type_name(actual)
  expected_type = _yaml_node_type_name(expected)
  if actual_type != expected_type:
    return (
        False,
        (
            f"at {path}: type mismatch (actual: {actual_type}, expected:"
            f" {expected_type})"
        ),
    )

  if expected_type == "null":
    return True, ""

  if isinstance(actual, yaml.ScalarNode) and isinstance(
      expected, yaml.ScalarNode
  ):
    if not _yaml_scalars_equal(actual, expected):
      return (
          False,
          (
              f'at {path}: scalar mismatch (actual: "{actual.value}"'
              f' [{actual.tag}], expected: "{expected.value}" [{expected.tag}])'
          ),
      )
    return True, ""

  if (
      isinstance(actual, yaml.Node)
      and isinstance(expected, yaml.Node)
      and actual.tag != expected.tag
  ):
    return (
        False,
        (
            f'at {path}: tag mismatch (actual: "{actual.tag}", expected:'
            f' "{expected.tag}")'
        ),
    )

  if isinstance(actual, yaml.SequenceNode) and isinstance(
      expected, yaml.SequenceNode
  ):
    if len(actual.value) != len(expected.value):
      return (
          False,
          (
              f"at {path}: sequence size mismatch (actual: {len(actual.value)},"
              f" expected: {len(expected.value)})"
          ),
      )
    for i, (a_elem, e_elem) in enumerate(zip(actual.value, expected.value)):
      ok, diff = _yaml_nodes_equal(a_elem, e_elem, f"{path}[{i}]", depth + 1)
      if not ok:
        return False, diff
    return True, ""

  if isinstance(actual, yaml.MappingNode) and isinstance(
      expected, yaml.MappingNode
  ):
    expected_map, err = _build_yaml_map(expected, path, "expected")
    if expected_map is None:
      return False, err

    actual_map, err = _build_yaml_map(actual, path, "actual")
    if actual_map is None:
      return False, err

    for key_str, expected_val in expected_map.items():
      if key_str not in actual_map:
        return False, f'at {path}: missing key "{key_str}"'
      ok, diff = _yaml_nodes_equal(
          actual_map[key_str], expected_val, f"{path}.{key_str}", depth + 1
      )
      if not ok:
        return False, diff

    for key_str in actual_map:
      if key_str not in expected_map:
        return False, f'at {path}: unexpected key "{key_str}"'

    return True, ""

  return False, f"at {path}: unhandled node types"


def _compare_yaml(actual_yaml: str, expected_yaml: str) -> tuple[bool, str]:
  try:
    expected_node = yaml.compose(expected_yaml, Loader=yaml.SafeLoader)
  except yaml.YAMLError as e:
    return False, f"failed to parse expected YAML: {e}"
  try:
    actual_node = yaml.compose(actual_yaml, Loader=yaml.SafeLoader)
  except yaml.YAMLError as e:
    return False, f"failed to parse actual YAML: {e}"
  return _yaml_nodes_equal(actual_node, expected_node)


def _has_expected_error_messages(expected_error_set: eval_pb.ErrorSet) -> bool:
  return any(bool(err.message) for err in expected_error_set.errors)


class EnvConformanceTestSuite(unittest.TestSuite):

  def __init__(self):
    super().__init__()
    self._load_tests()

  def _load_tests(self):
    suite_paths = self._all_test_files()
    if not suite_paths:
      raise ValueError("No test suites specified in TEST_FILES env var.")

    skip_tests = self._skip_tests()
    for suite_path in suite_paths:
      with open(suite_path, "rb") as data_file:
        data = data_file.read()
      suite = env_suite_pb.TestSuite()
      text_format.Parse(data, suite)
      suite_name = suite.name
      for section in suite.sections:
        section_name = section.name
        for test in section.tests:
          test_name = test.name
          full_test_name = f"{suite_name}/{section_name}/{test_name}"
          skip = _should_skip_test(skip_tests, full_test_name)
          self.addTest(
              EnvConformanceTest(
                  test,
                  full_test_name,
                  skip_tests,
                  skip,
              )
          )

  def _skip_tests(self) -> list[str]:
    env_skip_tests = os.environ.get("SKIP_TESTS", "")
    return [s.strip() for s in env_skip_tests.split(",") if s.strip()]

  def _all_test_files(self) -> list[str]:
    r = runfiles.Create()
    test_files: list[str] = []
    env_test_files = os.environ.get("TEST_FILES")
    if env_test_files:
      for f in env_test_files.split(","):
        if not f:
          continue
        location = r.Rlocation(f)
        if location:
          test_files.append(location)
        else:
          raise ValueError(f"Could not resolve runfiles path: {f}")
    return sorted(test_files)


class EnvConformanceTest(absltest.TestCase):

  def __init__(
      self,
      test_case: env_suite_pb.TestCase,
      full_test_name: str,
      skip_tests: Sequence[str],
      skip: bool,
  ):
    self._test_case = test_case
    self._full_test_name = full_test_name
    self._skip_tests = list(skip_tests)
    self._skip = skip
    self.descriptor_pool = descriptor_pool.Default()

    def _function():
      self._run_env_test()

    setattr(self, full_test_name, _function)
    super().__init__(full_test_name)

  def _run_env_test(self):
    if self._skip:
      self.skipTest(f"Skipping test: {self._full_test_name}")

    env_config_case = self._test_case.WhichOneof("env_config")
    config: cel.EnvConfig | None = None
    config_error: Exception | None = None
    if env_config_case == "env_yaml":
      try:
        config = cel.NewEnvConfigFromYaml(self._test_case.env_yaml)
      except Exception as e:  # pylint: disable=broad-except
        config_error = e
    elif env_config_case == "env":
      self.fail(
          "Proto Environment input is not yet supported in"
          f" {self._full_test_name}"
      )
    else:
      self.fail(f"No env_config specified in {self._full_test_name}")

    output = self._test_case.output
    has_exported_yaml = bool(output.exported_env_yaml)
    has_expected_errors = len(output.errors) > 0
    has_expr_tests = len(self._test_case.expr_tests) > 0

    if not has_exported_yaml and not has_expected_errors and not has_expr_tests:
      self.fail(
          "No expected output or expr_tests specified in"
          f" {self._full_test_name}"
      )

    if has_expected_errors:
      if has_exported_yaml or has_expr_tests:
        self.fail(
            "Cannot specify env-level errors together with exported_env_yaml"
            f" or expr_tests in {self._full_test_name}"
        )
      if config_error is not None:
        self._verify_error_messages(str(config_error), output)
        return
      assert config is not None
      self._verify_env_build_error(config, output)
      return

    if config_error is not None:
      self.fail(
          f"Failed to parse env_yaml in {self._full_test_name}: {config_error}"
      )
    assert config is not None

    if has_exported_yaml:
      actual_yaml = config.to_yaml()
      ok, diff = _compare_yaml(actual_yaml, output.exported_env_yaml)
      self.assertTrue(
          ok,
          f"Env YAML mismatch in {self._full_test_name}: {diff}\n"
          f"Actual YAML:\n{actual_yaml}\n"
          f"Expected YAML:\n{output.exported_env_yaml}",
      )

    if has_expr_tests:
      self._verify_expr_tests(config)

  def _verify_error_messages(
      self, actual_message: str, expected_output: env_suite_pb.TestOutput
  ):
    for matcher in expected_output.errors:
      if not matcher.error:
        continue
      has_empty = False
      matched = False
      for expected_substr in matcher.error:
        if not expected_substr:
          has_empty = True
          continue
        if expected_substr in actual_message:
          matched = True
      self.assertFalse(
          has_empty,
          "ErrorMatcher.error entries must be non-empty; use an empty "
          "ErrorMatcher (errors {}) to match any error.",
      )
      expected_list = '", "'.join(matcher.error)
      self.assertTrue(
          matched,
          f'Actual error message:\n  "{actual_message}"\n'
          f'did not match any of:\n  ["{expected_list}"]',
      )

  def _verify_eval_error_messages(
      self, actual_message: str, expected_error_set: eval_pb.ErrorSet
  ):
    for expected_err in expected_error_set.errors:
      if expected_err.message:
        self.assertIn(expected_err.message, actual_message)

  def _verify_env_build_error(
      self, config: cel.EnvConfig, expected_output: env_suite_pb.TestOutput
  ):
    try:
      env = cel.NewEnv(descriptor_pool=self.descriptor_pool, config=config)
      # Compiler and runtime are built lazily in cel-python; trigger both.
      expr = env.compile("true")
      res = expr.eval()
    except Exception as e:  # pylint: disable=broad-except
      self._verify_error_messages(str(e), expected_output)
      return

    if res.type() == cel.Type.ERROR:
      self._verify_error_messages(str(res.value()), expected_output)
      return

    self.fail(f"Expected error in {self._full_test_name}, but succeeded.")

  def _verify_expr_tests(self, config: cel.EnvConfig):
    env = cel.NewEnv(descriptor_pool=self.descriptor_pool, config=config)

    for i, expr_test in enumerate(self._test_case.expr_tests):
      sub_name = expr_test.name if expr_test.name else f"#{i}"
      sub_test_name = f"{self._full_test_name}/{sub_name}"
      if _should_skip_test(self._skip_tests, sub_test_name):
        continue
      with self.subTest(sub_test_name):
        self._verify_expr_test(env, expr_test, sub_test_name)

  def _verify_expr_test(
      self,
      env: cel.Env,
      expr_test: expr_suite_pb.TestCase,
      sub_test_name: str,
  ):
    if expr_test.HasField("env"):
      self.fail(f"Sub-test env override is not supported in {sub_test_name}")
    if expr_test.HasField("input_context"):
      self.fail(
          f"Sub-test input_context is not yet supported in {sub_test_name}"
      )
    if expr_test.disable_check:
      self.fail(f"Sub-test disable_check is not supported in {sub_test_name}")
    if not expr_test.expr:
      self.fail(f"Sub-test expr must not be empty in {sub_test_name}")

    output = expr_test.output
    result_kind = output.WhichOneof("result_kind")
    if not expr_test.HasField("deduced_type") and result_kind is None:
      self.fail(
          f"Sub-test must specify output or deduced_type in {sub_test_name}"
      )

    compiled_expr = self._verify_checked_expr(env, expr_test, sub_test_name)
    if compiled_expr is None or result_kind is None:
      return

    self._verify_expr_eval(env, expr_test, sub_test_name, compiled_expr)

  def _verify_checked_expr(
      self,
      env: cel.Env,
      expr_test: expr_suite_pb.TestCase,
      sub_test_name: str,
  ) -> cel.Expression | None:
    output = expr_test.output
    result_kind = output.WhichOneof("result_kind")

    # Only allow eval_error to satisfy a compile-time failure when at least one
    # non-empty expected error message is specified (and deduced_type is unset).
    # An empty eval_error {} must still pass compilation so type-checking errors
    # are not silently bypassed.
    if (
        result_kind == "eval_error"
        and not expr_test.HasField("deduced_type")
        and _has_expected_error_messages(output.eval_error)
    ):
      try:
        compiled_expr = env.compile(expr_test.expr)
      except Exception as e:  # pylint: disable=broad-except
        self._verify_eval_error_messages(str(e), output.eval_error)
        return None
    else:
      try:
        compiled_expr = env.compile(expr_test.expr)
      except Exception as e:  # pylint: disable=broad-except
        self.fail(
            f"Failed to compile expr '{expr_test.expr}' in {sub_test_name}: {e}"
        )

    if expr_test.HasField("deduced_type"):
      self._assert_deduced_type(
          compiled_expr, expr_test.deduced_type, sub_test_name
      )

    return compiled_expr

  def _assert_deduced_type(
      self,
      compiled_expr: cel.Expression,
      expected_type: checked_pb.Type,
      sub_test_name: str,
  ):
    packed = any_pb.Any()
    packed.ParseFromString(compiled_expr.serialize())
    checked_expr = checked_pb.CheckedExpr()
    self.assertTrue(
        packed.Unpack(checked_expr),
        f"Failed to unpack CheckedExpr in {sub_test_name}",
    )
    root_id = checked_expr.expr.id
    if root_id in checked_expr.type_map:
      got_type = checked_expr.type_map[root_id]
    else:
      # Per CheckedExpr, DYN types are omitted from type_map.
      got_type = checked_pb.Type()
      got_type.dyn.SetInParent()

    self.assertEqual(
        got_type,
        expected_type,
        f"Deduced type mismatch in {sub_test_name}:\n"
        f"got:\n{got_type}\nwanted:\n{expected_type}",
    )

  def _resolve_input_value(
      self, env: cel.Env, input_value: expr_suite_pb.InputValue
  ) -> Any:
    kind = input_value.WhichOneof("kind")
    if kind == "value":
      return self._convert_value(input_value.value)
    if kind == "expr":
      val = env.compile(input_value.expr).eval()
      if val.type() == cel.Type.ERROR:
        self.fail(f"Failed to evaluate input expr '{input_value.expr}': {val}")
      return val.plain_value()
    self.fail("Input value kind is not set")

  def _verify_expr_eval(
      self,
      env: cel.Env,
      expr_test: expr_suite_pb.TestCase,
      sub_test_name: str,
      compiled_expr: cel.Expression,
  ):
    output = expr_test.output
    result_kind = output.WhichOneof("result_kind")

    inputs: dict[str, Any] = {}
    for var_name, input_val in expr_test.input.items():
      inputs[var_name] = self._resolve_input_value(env, input_val)

    activation = env.Activation(inputs)
    eval_exception: Exception | None = None
    result: cel.Value | None = None
    try:
      result = compiled_expr.eval(activation)
    except Exception as e:  # pylint: disable=broad-except
      eval_exception = e

    if result_kind == "eval_error":
      if eval_exception is not None:
        self._verify_eval_error_messages(str(eval_exception), output.eval_error)
      elif result is not None and result.type() == cel.Type.ERROR:
        self._verify_eval_error_messages(str(result.value()), output.eval_error)
      else:
        self.fail(f"Expected error in {sub_test_name}, but got value: {result}")
      return

    if result_kind in ("result_value", "result_expr"):
      if eval_exception is not None:
        self.fail(
            f"Failed to evaluate expr in {sub_test_name}: {eval_exception}"
        )
      assert result is not None
      if result.type() == cel.Type.ERROR:
        self.fail(
            f"Unexpected evaluation error in {sub_test_name}: {result.value()}"
        )

      if result_kind == "result_value":
        self._assert_value(result, output.result_value, sub_test_name)
      else:
        expected_val = env.compile(output.result_expr).eval()
        if expected_val.type() == cel.Type.ERROR:
          self.fail(
              f"Failed to evaluate result_expr in {sub_test_name}:"
              f" {expected_val.value()}"
          )
        if (
            result.type() == cel.Type.DOUBLE
            and expected_val.type() == cel.Type.DOUBLE
            and math.isnan(result.value())
            and math.isnan(expected_val.value())
        ):
          return
        self.assertEqual(
            result.type(),
            expected_val.type(),
            f"Evaluation result type mismatch in {sub_test_name}:\n"
            f"got: {result.type()} ({result})\n"
            f"wanted: {expected_val.type()} ({expected_val})",
        )
        self.assertTrue(
            result.equals(expected_val),
            f"Evaluation result mismatch in {sub_test_name}:\n"
            f"got: {result}\nwanted: {expected_val}",
        )
      return

    if result_kind == "unknown":
      self.fail(
          f"Unknown result assertions are not yet supported in {sub_test_name}"
      )
    self.fail(f"Unexpected unset result_kind in {sub_test_name}")

  def _convert_value(self, value: value_pb.Value) -> Any:
    kind = value.WhichOneof("kind")
    if kind == "null_value":
      return None
    if kind == "bool_value":
      return value.bool_value
    if kind == "int64_value":
      return value.int64_value
    if kind == "uint64_value":
      return value.uint64_value
    if kind == "double_value":
      return value.double_value
    if kind == "string_value":
      return value.string_value
    if kind == "bytes_value":
      return value.bytes_value
    if kind == "object_value":
      desc = self.descriptor_pool.FindMessageTypeByName(
          value.object_value.TypeName()
      )
      proto = message_factory.GetMessageClass(desc)()
      value.object_value.Unpack(proto)
      return proto
    if kind == "list_value":
      return [self._convert_value(v) for v in value.list_value.values]
    if kind == "map_value":
      return {
          self._convert_value(e.key): self._convert_value(e.value)
          for e in value.map_value.entries
      }
    if kind == "enum_value":
      return value.enum_value.value
    if kind == "type_value":
      return self._type_by_name(value.type_value)
    self.fail(f"Unsupported value type: {value}")

  def _type_by_name(self, type_name: str) -> cel.Type:
    if type_name == "dyn":
      return cel.Type.DYN
    if type_name in ("null", "null_type"):
      return cel.Type.NULL
    if type_name == "bool":
      return cel.Type.BOOL
    if type_name == "int":
      return cel.Type.INT
    if type_name == "uint":
      return cel.Type.UINT
    if type_name == "double":
      return cel.Type.DOUBLE
    if type_name == "string":
      return cel.Type.STRING
    if type_name == "bytes":
      return cel.Type.BYTES
    if type_name == "list":
      return cel.Type.LIST
    if type_name == "map":
      return cel.Type.MAP
    if type_name in ("timestamp", "google.protobuf.Timestamp"):
      return cel.Type.TIMESTAMP
    if type_name in ("duration", "google.protobuf.Duration"):
      return cel.Type.DURATION
    if type_name == "type":
      return cel.Type.TYPE
    if self.descriptor_pool.FindMessageTypeByName(type_name) is not None:
      return cel.Type(type_name)
    if self.descriptor_pool.FindEnumTypeByName(type_name) is not None:
      return cel.Type(type_name)
    self.fail(f"Unsupported type: {type_name}")

  def _assert_value(
      self,
      result: cel.Value,
      expected_value: value_pb.Value,
      sub_test_name: str,
  ):
    kind = expected_value.WhichOneof("kind")
    if kind == "null_value":
      self.assertEqual(result.type(), cel.Type.NULL, sub_test_name)
      self.assertIsNone(result.value(), sub_test_name)
    elif kind == "bool_value":
      self.assertEqual(result.type(), cel.Type.BOOL, sub_test_name)
      self.assertIs(result.value(), expected_value.bool_value, sub_test_name)
    elif kind == "int64_value":
      self.assertEqual(result.type(), cel.Type.INT, sub_test_name)
      self.assertEqual(
          result.value(), expected_value.int64_value, sub_test_name
      )
    elif kind == "uint64_value":
      self.assertEqual(result.type(), cel.Type.UINT, sub_test_name)
      self.assertEqual(
          result.value(), expected_value.uint64_value, sub_test_name
      )
    elif kind == "double_value":
      self.assertEqual(result.type(), cel.Type.DOUBLE, sub_test_name)
      if math.isnan(expected_value.double_value):
        self.assertTrue(math.isnan(result.value()), sub_test_name)
      else:
        self.assertEqual(
            result.value(), expected_value.double_value, sub_test_name
        )
    elif kind == "string_value":
      self.assertEqual(result.type(), cel.Type.STRING, sub_test_name)
      self.assertEqual(
          result.value(), expected_value.string_value, sub_test_name
      )
    elif kind == "bytes_value":
      self.assertEqual(result.type(), cel.Type.BYTES, sub_test_name)
      self.assertEqual(
          bytes(result.value()), expected_value.bytes_value, sub_test_name
      )
    elif kind == "list_value":
      self.assertEqual(result.type(), cel.Type.LIST, sub_test_name)
      actual = result.value()
      expected = expected_value.list_value
      self.assertLen(actual, len(expected.values), sub_test_name)
      for actual_elem, expected_elem in zip(actual, expected.values):
        self._assert_value(actual_elem, expected_elem, sub_test_name)
    elif kind == "map_value":
      self.assertEqual(result.type(), cel.Type.MAP, sub_test_name)
      actual = result.value()
      expected = expected_value.map_value
      self.assertLen(actual, len(expected.entries), sub_test_name)
      for entry in expected.entries:
        expected_key = self._convert_value(entry.key)
        self.assertIn(expected_key, actual, sub_test_name)
        self._assert_value(actual[expected_key], entry.value, sub_test_name)
    elif kind == "object_value":
      desc = self.descriptor_pool.FindMessageTypeByName(
          expected_value.object_value.TypeName()
      )
      proto = message_factory.GetMessageClass(desc)()
      expected_value.object_value.Unpack(proto)
      if proto.DESCRIPTOR.full_name == "google.protobuf.Duration":
        self.assertEqual(result.type(), cel.Type.DURATION, sub_test_name)
        self.assertEqual(result.value(), proto.ToTimedelta(), sub_test_name)
      elif proto.DESCRIPTOR.full_name == "google.protobuf.Timestamp":
        self.assertEqual(result.type(), cel.Type.TIMESTAMP, sub_test_name)
        self.assertEqual(
            result.value(),
            proto.ToDatetime().replace(tzinfo=datetime.timezone.utc),
            sub_test_name,
        )
      else:
        self.assertEqual(
            result.type(), cel.Type(proto.DESCRIPTOR.full_name), sub_test_name
        )
        self.assertEqual(result.value(), proto, sub_test_name)
    elif kind == "type_value":
      self.assertEqual(result.type(), cel.Type.TYPE, sub_test_name)
      self.assertEqual(
          result.value(),
          self._type_by_name(expected_value.type_value),
          sub_test_name,
      )
    elif kind == "enum_value":
      self.assertEqual(result.type(), cel.Type.INT, sub_test_name)
      self.assertEqual(
          result.value(), expected_value.enum_value.value, sub_test_name
      )
    else:
      self.fail(f"Unsupported value type in {sub_test_name}: {expected_value}")


if __name__ == "__main__":
  absltest.main(defaultTest="EnvConformanceTestSuite")
