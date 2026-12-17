# Copyright 2025 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#      https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Basic tests for cel-python."""

import datetime
import gc
import importlib
import importlib.abc
import sys
from typing import Any

from google.protobuf import message_factory

from cel.expr import checked_pb2 as checked_pb
from google.protobuf import any_pb2 as any_pb
from google.protobuf import duration_pb2 as duration_pb
from google.protobuf import timestamp_pb2 as timestamp_pb
from absl.testing import absltest
from absl.testing import parameterized
from cel.expr.conformance.proto2 import test_all_types_pb2 as test_all_types_pb
from cel_expr_python import cel
from cel_expr_python import leak_check
from cel_expr_python.ext import ext_optional


@leak_check.leak_checked
@absltest.skipThisClass("Base class")
class _CelTestBase(parameterized.TestCase):
  options: cel.Options = cel.Options()

  def setUp(self):
    super().setUp()

    self.env = cel.NewEnv(
        variables={
            "var_bool": cel.Type.BOOL,
            "var_int": cel.Type.INT,
            "var_uint": cel.Type.UINT,
            "var_double": cel.Type.DOUBLE,
            "var_str": cel.Type.STRING,
            "var_bytes": cel.Type.BYTES,
            "var_msg": cel.Type("cel.expr.conformance.proto2.TestAllTypes"),
            "var_string_list": cel.Type.List(cel.Type.STRING),
            "var_timestamp": cel.Type.TIMESTAMP,
            "var_duration": cel.Type.DURATION,
            "var_dyn_list": cel.Type.LIST,
            "var_int_map": cel.Type.Map(cel.Type.INT, cel.Type.STRING),
            "var_string_map": cel.Type.Map(cel.Type.STRING, cel.Type.BOOL),
            "var_dyn_map": cel.Type.MAP,
            "var_opt_int": cel.Type.Optional(cel.Type.INT),
            "var_dyn": cel.Type.DYN,
        },
        extensions=[ext_optional.ExtOptional()],
        options=self.options,
    )

  def tearDown(self):
    """Tears down the test environment."""
    super().tearDown()

    gc.collect()
    # Assert that all Arenas have been garbage-collected
    self.assertEqual(cel._InternalArena._get_instance_count(), 0)

  def _eval(
      self,
      expression: str,
      data: dict[str, object] | None = None,
      expected_return_type: cel.Type | None = None,
  ) -> cel.Value:
    if data is None:
      data = {}
    expr: cel.Expression = self.env.compile(expression)
    if expected_return_type is not None:
      self.assertTrue(
          expected_return_type.is_assignable_from(expr.return_type())
      )
    act: cel.Activation = self.env.Activation(data)
    return expr.eval(act)

  def testUnsetVar(self):
    res: cel.Value = self._eval("var_bool", {})
    self.assertEqual(res.type(), cel.Type.ERROR)
    self.assertIn(
        'No value with name "var_bool" found in Activation', res.value()
    )
    self.assertEqual(res, self._eval("var_bool", {}))
    self.assertNotEqual(res, res.value())
    self.assertNotEqual(res.value(), res)
    self.assertNotEqual(res, self._eval("var_str", {"var_str": res.value()}))
    self.assertFalse(res.equals(res))
    self.assertFalse(res.equals(self._eval("var_bool", {})))
    self.assertFalse(res.equals(self._eval("true")))

  def testEvalNull(self):
    res: cel.Value = self._eval("null", expected_return_type=cel.Type.NULL)
    self.assertEqual(res.type(), cel.Type.NULL)
    self.assertEqual(res, None)  # pylint: disable=g-generic-assert
    self.assertEqual(None, res)  # pylint: disable=g-generic-assert
    self.assertIsNone(res.value())
    self.assertIsNone(res.plain_value())

    # Non-idiomatic use of None to represent CEL null value.
    # We are doing this just to test that the value is properly evaluated.
    res = self._eval(
        "var_dyn", {"var_dyn": None}, expected_return_type=cel.Type.DYN
    )
    self.assertIsNone(res.value())
    res = self._eval("var_dyn == null", {"var_dyn": None})
    self.assertTrue(res.value())
    res = self._eval("type(var_dyn) == null_type", {"var_dyn": None})
    self.assertTrue(res.value())

  def testEvalBool(self):
    res: cel.Value = self._eval("true", expected_return_type=cel.Type.BOOL)
    self.assertEqual(res.type(), cel.Type.BOOL)
    self.assertEqual(res, True)  # pylint: disable=g-generic-assert
    self.assertEqual(True, res)  # pylint: disable=g-generic-assert
    self.assertEqual(res, 1)
    self.assertEqual(1, res)
    self.assertEqual(res, self._eval("1"))
    self.assertTrue(res.equals(self._eval("true")))
    self.assertFalse(res.equals(self._eval("1")))
    with self.assertRaises(TypeError):
      non_cel_val: Any = True
      res.equals(non_cel_val)
    self.assertEqual(res.value(), True)
    self.assertEqual(res.plain_value(), True)
    res = self._eval("false")
    self.assertEqual(res, False)  # pylint: disable=g-generic-assert
    self.assertEqual(res, 0)
    self.assertEqual(self._eval("[false]"), [0])
    self.assertFalse(self._eval("[false]").equals(self._eval("[0]")))
    self.assertEqual(res.value(), False)
    res = self._eval("1 + 1 == 2")
    self.assertEqual(res.value(), True)
    res = self._eval(
        "var_bool", {"var_bool": True}, expected_return_type=cel.Type.BOOL
    )
    self.assertEqual(res.type(), cel.Type.BOOL)
    self.assertEqual(res.value(), True)
    res = self._eval("var_bool", {"var_bool": False})
    self.assertEqual(res.type(), cel.Type.BOOL)
    self.assertEqual(res.value(), False)

  def testEvalInt64(self):
    res: cel.Value = self._eval("42", expected_return_type=cel.Type.INT)
    self.assertEqual(res.type(), cel.Type.INT)
    self.assertEqual(res, 42)
    self.assertEqual(42, res)
    self.assertNotEqual(res, 43)
    self.assertEqual(res, self._eval("40 + 2"))
    self.assertEqual(res.value(), 42)
    self.assertEqual(res.plain_value(), 42)
    res = self._eval("1000 + 200 + 30 + 4")
    self.assertEqual(res.value(), 1234)
    res = self._eval(
        "var_int", {"var_int": 42}, expected_return_type=cel.Type.INT
    )
    self.assertEqual(res.type(), cel.Type.INT)
    self.assertEqual(res.value(), 42)
    res = self._eval("var_int / 2", {"var_int": 42})
    self.assertEqual(res.type(), cel.Type.INT)
    self.assertEqual(res.value(), 21)
    res = self._eval("var_int", {"var_int": CompatibleNumber("42")})
    self.assertEqual(res.type(), cel.Type.INT)
    self.assertEqual(res.value(), 42)
    res = self._eval("var_int", {"var_int": 1000000000000000000000000})
    self.assertEqual(res.type(), cel.Type.ERROR)
    self.assertTrue(
        "int too large" in res.value() or "int too big" in res.value(),
        msg=f"Unexpected error message: {res.value()}",
    )
    res = self._eval("var_int - 2", {"var_int": 3.14})
    self.assertEqual(res.type(), cel.Type.ERROR)
    self.assertIn(
        "'float' object cannot be interpreted as an integer",
        res.value(),
    )
    res = self._eval("var_int", {"var_int": IncompatibleNumber("42")})
    self.assertEqual(res.type(), cel.Type.ERROR)
    self.assertIn(
        "'IncompatibleNumber' object cannot be interpreted as an integer",
        res.value(),
    )

  def testEvalInt64_OutOfRange(self):
    with self.assertRaises(Exception) as e:
      self._eval("18446744073709551615")
    assert "invalid int literal" in str(e.exception)

  def testEvalUint64(self):
    res: cel.Value = self._eval("42u", expected_return_type=cel.Type.UINT)
    self.assertEqual(res.type(), cel.Type.UINT)
    self.assertEqual(res.value(), 42)
    self.assertEqual(res.plain_value(), 42)
    res = self._eval("18446744073709551615u")
    self.assertEqual(res.value(), 18446744073709551615)
    self.assertEqual(res.plain_value(), 18446744073709551615)
    res = self._eval(
        "var_uint", {"var_uint": 42}, expected_return_type=cel.Type.UINT
    )
    self.assertEqual(res.type(), cel.Type.UINT)
    self.assertEqual(res.value(), 42)
    res = self._eval("var_uint + 1u", {"var_uint": 42})
    self.assertEqual(res.type(), cel.Type.UINT)
    self.assertEqual(res.value(), 43)
    res = self._eval("var_uint + 1u", {"var_uint": -42})
    self.assertEqual(res.type(), cel.Type.ERROR)
    self.assertTrue(
        "can't convert negative value to unsigned int" in res.value()
        or "can't convert negative int to unsigned" in res.value(),
        msg=f"Unexpected error message: {res.value()}",
    )

  def testEvalDouble(self):
    res: cel.Value = self._eval("3.14", expected_return_type=cel.Type.DOUBLE)
    self.assertEqual(res.type(), cel.Type.DOUBLE)
    self.assertAlmostEqual(res.value(), 3.14, places=3)
    self.assertAlmostEqual(res.plain_value(), 3.14, places=3)  # pyrefly: ignore[no-matching-overload]
    res = self._eval("3.14 / 2.0")
    self.assertAlmostEqual(res.value(), 1.57, places=3)
    res = self._eval(
        "var_double", {"var_double": 42.0}, expected_return_type=cel.Type.DOUBLE
    )
    self.assertEqual(res.type(), cel.Type.DOUBLE)
    self.assertAlmostEqual(res.value(), 42.0, places=3)
    res = self._eval("var_double + 1.0", {"var_double": 42})
    self.assertEqual(res.type(), cel.Type.DOUBLE)
    self.assertEqual(res.value(), 43)
    res = self._eval("var_double/0.0", {"var_double": 42})
    self.assertEqual(res.type(), cel.Type.DOUBLE)
    self.assertEqual(res.value(), float("inf"))  # is infinity

  def testEvalString(self):
    res: cel.Value = self._eval('"world"', expected_return_type=cel.Type.STRING)
    self.assertEqual(res.type(), cel.Type.STRING)
    self.assertEqual(res.value(), "world")
    self.assertEqual(res.plain_value(), "world")
    res = self._eval('"Hello, " + "world!"')
    self.assertEqual(res.value(), "Hello, world!")
    res = self._eval(
        "var_str", {"var_str": "Hello"}, expected_return_type=cel.Type.STRING
    )
    self.assertEqual(res.type(), cel.Type.STRING)
    self.assertEqual(res.value(), "Hello")
    res = self._eval("var_str + ', ' + var_str + '!'", {"var_str": "Hello"})
    self.assertEqual(res.value(), "Hello, Hello!")
    res = self._eval("var_str", {"var_str": 42})
    self.assertEqual(res.type(), cel.Type.ERROR)
    self.assertIn(
        "Unexpected value type for 'var_str': int. (Expected STRING)",
        res.value(),
    )

  def testEvalBytes(self):
    res: cel.Value = self._eval("b'abcd'", expected_return_type=cel.Type.BYTES)
    self.assertEqual(res.type(), cel.Type.BYTES)
    self.assertEqual(res.value(), bytearray("abcd", "ascii"))
    self.assertEqual(res.plain_value(), bytearray("abcd", "ascii"))
    res = self._eval(
        "var_bytes",
        {"var_bytes": bytearray(b"Hello!")},
        expected_return_type=cel.Type.BYTES,
    )
    self.assertEqual(res.type(), cel.Type.BYTES)
    self.assertEqual(res.value(), bytearray(b"Hello!"))
    res = self._eval(
        "var_bytes + b' ' + var_bytes", {"var_bytes": bytearray(b"Hello!")}
    )
    self.assertEqual(res.type(), cel.Type.BYTES)
    self.assertEqual(res.value(), bytearray(b"Hello! Hello!"))

  def testProto(self):
    res: cel.Value = self._eval(
        "cel.expr.conformance.proto2.TestAllTypes{"
        "  single_string: 'hello', "
        "  single_uint64: 42u, "
        "  standalone_message: "
        "    cel.expr.conformance.proto2.TestAllTypes.NestedMessage{"
        "      bb: 1 + 2 + 3 + 4"
        "    }"
        "}",
        expected_return_type=cel.Type(
            "cel.expr.conformance.proto2.TestAllTypes"
        ),
    )
    self.assertEqual(
        res.type(), cel.Type("cel.expr.conformance.proto2.TestAllTypes")
    )
    msg = res.value()
    self.assertEqual(type(msg).__name__, "TestAllTypes")
    self.assertEqual(msg.single_string, "hello")
    self.assertEqual(msg.single_uint64, 42)
    self.assertEqual(msg.standalone_message.bb, 10)

    self.assertEqual(res.plain_value(), msg)

    msg = test_all_types_pb.TestAllTypes()
    msg.single_string = "Hey"
    msg.single_double = 3.14
    res = self._eval(
        "var_msg",
        {"var_msg": msg},
        expected_return_type=cel.Type(
            "cel.expr.conformance.proto2.TestAllTypes"
        ),
    )
    self.assertEqual(res.type().is_message(), True)
    self.assertTrue(
        cel.Type("cel.expr.conformance.proto2.TestAllTypes").is_assignable_from(
            res.type()
        )
    )
    self.assertEqual(
        res.type().name(), "cel.expr.conformance.proto2.TestAllTypes"
    )
    msg = res.value()
    self.assertEqual(type(msg).__name__, "TestAllTypes")
    self.assertEqual(msg.single_string, "Hey")
    self.assertEqual(msg.single_double, 3.14)

    res = self._eval(
        "var_msg.single_string + ', CEL! You are a piece of ' +"
        " string(var_msg.single_double)",
        {"var_msg": msg},
    )
    # TODO(b/516948297): Fix double to string conversion on macOS and
    # revert to self.assertEqual.
    self.assertTrue(res.value().startswith("Hey, CEL! You are a piece of 3.14"))

  def testProto_unexpectedType(self):
    msg = test_all_types_pb.TestAllTypes.NestedMessage
    res = self._eval("var_msg", {"var_msg": msg})
    self.assertEqual(res.type(), cel.Type.ERROR)
    self.assertRegex(
        res.value(),
        r"Unexpected value type for 'var_msg':"
        r" .*. \(Expected cel.expr.conformance.proto2.TestAllTypes\)",
    )

  @parameterized.named_parameters(
      ("message", "TestAllTypes{single_string: 'hello'}", True),
      ("list", "[TestAllTypes{single_string: 'hello'}]", True),
      ("nested_list", "[[1, 2], TestAllTypes{single_string: 'hello'}]", True),
      ("map_value", "{'k': TestAllTypes{single_string: 'hello'}}", True),
      (
          "nested_map_value",
          (
              "{'a': [1, 2], 'b': [3, 4], 'z':"
              " TestAllTypes{single_string: 'hello'}}"
          ),
          True,
      ),
      ("optional", "optional.of(TestAllTypes{single_string: 'hello'})", True),
      ("call_message", "show(TestAllTypes{single_string: 'hello'})", False),
      ("call_list", "show([TestAllTypes{single_string: 'hello'}])", False),
      (
          "call_nested_list",
          "show([[1, 2], TestAllTypes{single_string: 'hello'}])",
          False,
      ),
      (
          "call_map_value",
          "show({'k': TestAllTypes{single_string: 'hello'}})",
          False,
      ),
      (
          "call_nested_map_value",
          (
              "show({'a': [1, 2], 'b': [3, 4], 'z':"
              " TestAllTypes{single_string: 'hello'}})"
          ),
          False,
      ),
      (
          "call_second_arg",
          "show([1, 2], TestAllTypes{single_string: 'hello'})",
          False,
      ),
      (
          "call_optional",
          "show(optional.of(TestAllTypes{single_string: 'hello'}))",
          False,
      ),
  )
  def testProto_cannotFindMessageClass(self, expr: str, expect_exception: bool):
    orig_get_message_class = message_factory.GetMessageClass

    def failing_get_message_class(descriptor):
      del descriptor
      raise TypeError(
          "Couldn't build proto class because dependency X is missing"
      )

    try:
      message_factory.GetMessageClass = failing_get_message_class
      called = []

      def show(x):
        called.append(x)
        return "ok"

      def show_pair(a, b):
        called.append((a, b))
        return "ok"

      ext = cel.CelExtension(
          "show_ext",
          functions=[
              cel.FunctionDecl(
                  "show",
                  [
                      cel.Overload(
                          "show_any", cel.Type.STRING, [cel.Type.DYN], impl=show
                      ),
                      cel.Overload(
                          "show_pair",
                          cel.Type.STRING,
                          [cel.Type.DYN, cel.Type.DYN],
                          impl=show_pair,
                      ),
                  ],
              )
          ],
      )
      env = cel.NewEnv(
          extensions=[ext_optional.ExtOptional(), ext],
          options=self.options,
          container="cel.expr.conformance.proto2",
      )
      res = env.compile(expr).eval(env.Activation())
      if expect_exception:
        with self.assertRaisesRegex(
            TypeError, "Couldn't find message class for type"
        ):
          res.plain_value()
      else:
        # During evaluation of the function argument, the proto type will
        # fail to resolve to a message class, and the error will be
        # wrapped in an ERROR type. The function itself will not be called.
        self.assertEqual(res.type(), cel.Type.ERROR)
        self.assertIn("Couldn't find message class for type", res.value())
      self.assertEqual(called, [])
    finally:
      message_factory.GetMessageClass = orig_get_message_class

  def testCustomFunction_raisesException(self):
    def fail(x):
      raise ValueError(f"bad value: {x}")

    ext = cel.CelExtension(
        "fail_ext",
        functions=[
            cel.FunctionDecl(
                "fail",
                [
                    cel.Overload(
                        "fail_int", cel.Type.STRING, [cel.Type.INT], impl=fail
                    )
                ],
            )
        ],
    )
    env = cel.NewEnv(extensions=[ext], options=self.options)
    res = env.compile("fail(42)").eval(env.Activation())
    self.assertEqual(res.type(), cel.Type.ERROR)
    self.assertIn("bad value: 42", res.value())

  def testCustomFunction_invalidReturnWithBrokenRepr(self):
    class BrokenReprCallable:

      def __call__(self, x):
        del x
        return "not_an_int"

      def __repr__(self):
        raise RuntimeError("repr failed")

    env = cel.NewEnv(
        functions=[
            cel.FunctionDecl(
                "broken_repr",
                [
                    cel.Overload(
                        "broken_repr_int",
                        cel.Type.INT,
                        [cel.Type.INT],
                        impl=BrokenReprCallable(),
                    )
                ],
            )
        ],
        options=self.options,
    )
    res = env.compile("broken_repr(1)").eval()
    self.assertEqual(res.type(), cel.Type.ERROR)
    self.assertIn(
        "Unexpected value type for 'Python function '<unknown>''", res.value()
    )

  def testEvalList(self):
    res: cel.Value = self._eval(
        "[1, 'CEL', true]", expected_return_type=cel.Type.LIST
    )
    self.assertEqual(res.type(), cel.Type.LIST)
    self.assertEqual(res, [1, "CEL", True])
    self.assertEqual([1, "CEL", True], res)
    self.assertNotEqual(res, [1, "CEL", False])
    self.assertEqual(res.value(), [1, "CEL", True])
    self.assertEqual([1, "CEL", True], res.value())
    self.assertNotEqual(res.value(), [1, "CEL", False])
    self.assertEqual([item.value() for item in res.value()], [1, "CEL", True])
    self.assertEqual(res.plain_value(), [1, "CEL", True])

    self.assertEqual(
        self._eval("[[1, 2], [3]]"),
        [[1, 2], [3]],
    )
    self.assertEqual(
        self._eval("[[1, 2], [3]]").value(),
        [[1, 2], [3]],
    )
    self.assertEqual(
        self._eval("[1, 2]"),
        self._eval("[1, 2]"),
    )
    self.assertEqual(
        self._eval("[1, 2]").value(),
        self._eval("[1, 2]").value(),
    )
    self.assertNotEqual(
        self._eval("[1, 2]"),
        self._eval("[1, 3]"),
    )
    self.assertNotEqual(
        self._eval("[1, 2]").value(),
        self._eval("[1, 3]").value(),
    )

    res = self._eval("[1]", expected_return_type=cel.Type.List(cel.Type.INT))
    self.assertEqual(res.type(), cel.Type.LIST)
    self.assertEqual(res, [1])
    self.assertEqual(res.value(), [1])
    self.assertEqual(res.value()[0], 1)

    res = self._eval(
        "["
        "cel.expr.conformance.proto2.TestAllTypes{single_string: 'pi'},"
        "cel.expr.conformance.proto2.TestAllTypes{single_double: 3.14}"
        "]",
        expected_return_type=cel.Type.List(
            cel.Type("cel.expr.conformance.proto2.TestAllTypes")
        ),
    )
    res_list = res.value()
    self.assertLen(res_list, 2)
    self.assertEqual(res_list[0].value().single_string, "pi")
    self.assertEqual(res_list[1].value().single_double, 3.14)

    res = self._eval("var_string_list", {"var_string_list": ["foo", "bar"]})
    res_list = res.value()
    self.assertLen(res_list, 2)
    self.assertEqual(res_list[0].value(), "foo")
    self.assertEqual(res_list[1].value(), "bar")

    res = self._eval("var_dyn_list", {"var_dyn_list": ["pi", 3.14]})
    self.assertEqual(res.type(), cel.Type.LIST)
    self.assertEqual(res.plain_value(), ["pi", 3.14])
    res_list = res.value()
    self.assertLen(res_list, 2)
    self.assertEqual(res_list[0].type(), cel.Type.STRING)
    self.assertEqual(res_list[0].value(), "pi")
    self.assertEqual(res_list[1].type(), cel.Type.DOUBLE)
    self.assertAlmostEqual(res_list[1].value(), 3.14, places=3)

    # An Any with an unknown type_url succeeds at field selection (producing a
    # valid LIST of _CelListItemAccessors) and only fails when the element is
    # lazily unpacked, exercising PyCelListItemAccessor::IsError() so error
    # elements match identical errors but not plain str or STRING values.
    bad_msg = test_all_types_pb.TestAllTypes()
    bad_msg.repeated_any.add().type_url = (
        "type.googleapis.com/nonexistent.Message"
    )
    bad_list_item = self._eval(
        "var_msg.repeated_any", {"var_msg": bad_msg}
    ).value()[0]
    self.assertEqual(bad_list_item.type(), cel.Type.ERROR)
    self.assertEqual(
        bad_list_item,
        self._eval("var_msg.repeated_any", {"var_msg": bad_msg}).value()[0],
    )
    self.assertNotEqual(bad_list_item, bad_list_item.value())
    self.assertNotEqual(bad_list_item.value(), bad_list_item)
    self.assertNotEqual(
        bad_list_item,
        self._eval("var_str", {"var_str": bad_list_item.value()}),
    )
    self.assertFalse(bad_list_item.equals(bad_list_item))
    self.assertTrue(self._eval("[1, 2]").value()[0].equals(self._eval("1u")))

  def testEvalList_unexpectedType(self):
    res = self._eval("var_string_list", {"var_string_list": ["pi", 3.14]})
    self.assertEqual(res.type(), cel.Type.ERROR)
    self.assertIn(
        "Unexpected value type for 'var_string_list[1]': float. (Expected"
        " STRING)",
        res.value(),
    )

  def testEvalMap(self):
    res: cel.Value = self._eval(
        "{777: 'CEL', 42: 'Python'}",
        expected_return_type=cel.Type.Map(cel.Type.INT, cel.Type.STRING),
    )
    self.assertEqual(res.type(), cel.Type.MAP)
    self.assertEqual(res, {777: "CEL", 42: "Python"})
    self.assertEqual({777: "CEL", 42: "Python"}, res)
    self.assertNotEqual(res, {777: "CEL", 42: "C++"})
    res_map = res.value()
    self.assertLen(res_map, 2)
    self.assertEqual(res_map, {777: "CEL", 42: "Python"})
    self.assertEqual({777: "CEL", 42: "Python"}, res_map)
    self.assertNotEqual(res_map, {777: "CEL", 42: "C++"})
    self.assertEqual(res_map[777], "CEL")
    self.assertEqual(res_map[42], "Python")
    self.assertEqual(res.plain_value(), {777: "CEL", 42: "Python"})
    self.assertEqual(
        self._eval("{'a': [1, 2]}"),
        {"a": [1, 2]},
    )
    self.assertEqual(
        self._eval("{'a': [1, 2]}").value(),
        {"a": [1, 2]},
    )

    res = self._eval(
        "var_int_map",
        {"var_int_map": {777: "CEL", 42: "Python"}},
        expected_return_type=cel.Type.Map(cel.Type.INT, cel.Type.STRING),
    )
    self.assertEqual(res.type(), cel.Type.MAP)
    res_map = res.value()
    self.assertLen(res_map, 2)
    self.assertEqual(res_map[777].value(), "CEL")
    self.assertEqual(res_map[42].value(), "Python")
    self.assertEqual(res.plain_value(), {777: "CEL", 42: "Python"})

    # An Any with an unknown type_url succeeds at field selection (producing a
    # valid MAP whose entries are _CelMapItemAccessors) and only fails when the
    # entry is lazily unpacked, exercising PyCelMapItemAccessor::IsError() so
    # error entries match identical errors but not plain str or STRING values.
    bad_msg = test_all_types_pb.TestAllTypes()
    bad_msg.map_int64_any[1].type_url = (
        "type.googleapis.com/nonexistent.Message"
    )
    bad_map_item = self._eval(
        "var_msg.map_int64_any", {"var_msg": bad_msg}
    ).value()[1]
    self.assertEqual(bad_map_item.type(), cel.Type.ERROR)
    self.assertEqual(
        bad_map_item,
        self._eval("var_msg.map_int64_any", {"var_msg": bad_msg}).value()[1],
    )
    self.assertNotEqual(bad_map_item, bad_map_item.value())
    self.assertNotEqual(bad_map_item.value(), bad_map_item)
    self.assertNotEqual(
        bad_map_item,
        self._eval("var_str", {"var_str": bad_map_item.value()}),
    )
    self.assertFalse(bad_map_item.equals(bad_map_item))
    self.assertTrue(
        self._eval("{'a': 1}").value()["a"].equals(self._eval("1.0"))
    )

    res = self._eval(
        "var_string_map", {"var_string_map": {"CEL": True, "Python": 42}}
    )
    self.assertEqual(res.type(), cel.Type.ERROR)
    self.assertIn(
        "Unexpected value type for 'var_string_map['Python'] -> 42': int."
        " (Expected BOOL)",
        res.value(),
    )

  def testEvalMap_keyTypes(self):
    self.assertEqual(
        cel.Type.Map(cel.Type.INT, cel.Type.STRING).name(), "MAP<INT, STRING>"
    )
    self.assertEqual(
        cel.Type.Map(cel.Type.UINT, cel.Type.DOUBLE).name(), "MAP<UINT, DOUBLE>"
    )
    self.assertEqual(
        cel.Type.Map(cel.Type.BOOL, cel.Type.LIST).name(),
        "MAP<BOOL, LIST<DYN>>",
    )
    self.assertEqual(
        cel.Type.Map(cel.Type.STRING, cel.Type.INT).name(),
        "MAP<STRING, INT>",
    )
    with self.assertRaises(Exception) as e:
      cel.Type.Map(cel.Type("foo.bar.Baz"), cel.Type.STRING)
    self.assertIn("Unsupported map key type: foo.bar.Baz", str(e.exception))

  def testEvalTimestamp(self):
    # google.protobuf.Timestamp
    ts = timestamp_pb.Timestamp()

    res: cel.Value = self._eval(
        "timestamp('2025-01-01T00:00:00Z')",
        expected_return_type=cel.Type.TIMESTAMP,
    )
    self.assertEqual(res.type(), cel.Type.TIMESTAMP)
    self.assertEqual(res.type(), cel.Type("google.protobuf.Timestamp"))
    self.assertEqual(
        res.value(),
        datetime.datetime(2025, 1, 1, tzinfo=datetime.timezone.utc),
    )
    self.assertEqual(
        res.plain_value(),
        datetime.datetime(2025, 1, 1, tzinfo=datetime.timezone.utc),
    )

    res = self._eval(
        "var_timestamp",
        {
            "var_timestamp": datetime.datetime(
                2025, 9, 23, tzinfo=datetime.timezone.utc
            )
        },
        expected_return_type=cel.Type.TIMESTAMP,
    )
    self.assertEqual(res.type(), cel.Type.TIMESTAMP)
    ts.FromDatetime(
        datetime.datetime(2025, 9, 23, tzinfo=datetime.timezone.utc)
    )
    self.assertEqual(
        res.value(),
        datetime.datetime(2025, 9, 23, tzinfo=datetime.timezone.utc),
    )
    self.assertEqual(
        res.plain_value(),
        datetime.datetime(2025, 9, 23, tzinfo=datetime.timezone.utc),
    )

    ts.FromDatetime(
        datetime.datetime(2025, 1, 2, 3, 4, 5, tzinfo=datetime.timezone.utc)
    )
    res = self._eval(
        "var_timestamp",
        {"var_timestamp": ts},
    )
    self.assertEqual(res.type(), cel.Type.TIMESTAMP)
    self.assertEqual(
        res.value(),
        datetime.datetime(2025, 1, 2, 3, 4, 5, tzinfo=datetime.timezone.utc),
    )
    self.assertEqual(
        res.plain_value(),
        datetime.datetime(2025, 1, 2, 3, 4, 5, tzinfo=datetime.timezone.utc),
    )

    res = self._eval(
        "var_timestamp",
        {"var_timestamp": "yesterday"},
    )
    self.assertEqual(res.type(), cel.Type.ERROR)
    self.assertIn(
        "Unexpected value type for 'var_timestamp': str. (Expected TIMESTAMP)",
        res.value(),
    )

    ts.seconds = -1000000000000
    res = self._eval(
        "var_timestamp",
        {"var_timestamp": ts},
    )
    self.assertEqual(res.type(), cel.Type.ERROR)
    self.assertIn(
        'Timestamp "-29719-04-05T22:13:20Z" below minimum allowed timestamp'
        ' "1-01-01T00:00:00Z"',
        res.value(),
    )

  def testEvalDuration(self):
    # google.protobuf.Duration
    dur = duration_pb.Duration()

    res: cel.Value = self._eval(
        "duration('1m40s')", expected_return_type=cel.Type.DURATION
    )
    self.assertEqual(res.type(), cel.Type.DURATION)
    self.assertEqual(res.type(), cel.Type("google.protobuf.Duration"))
    self.assertEqual(res.value(), datetime.timedelta(seconds=100))
    self.assertEqual(res.plain_value(), datetime.timedelta(seconds=100))

    res = self._eval(
        "var_duration",
        {"var_duration": datetime.timedelta(seconds=999)},
        expected_return_type=cel.Type.DURATION,
    )
    self.assertEqual(res.type(), cel.Type.DURATION)
    self.assertEqual(res.value(), datetime.timedelta(seconds=999))
    self.assertEqual(res.plain_value(), datetime.timedelta(seconds=999))

    dur.FromMilliseconds(123456)
    res = self._eval(
        "var_duration",
        {"var_duration": dur},
    )
    self.assertEqual(res.type(), cel.Type.DURATION)
    self.assertEqual(
        res.value(), datetime.timedelta(seconds=123, microseconds=456000)
    )
    self.assertEqual(
        res.plain_value(), datetime.timedelta(seconds=123, microseconds=456000)
    )

    res = self._eval(
        "var_duration",
        {"var_duration": "forever"},
    )
    self.assertEqual(res.type(), cel.Type.ERROR)
    self.assertIn(
        "Unexpected value type for 'var_duration': str. (Expected DURATION)",
        res.value(),
    )

    dur.seconds = 1000000000000
    res = self._eval(
        "var_duration",
        {"var_duration": dur},
    )
    self.assertEqual(res.type(), cel.Type.ERROR)
    self.assertIn(
        'Duration "277777777h46m40.456s" above maximum allowed duration '
        '"87660000h0.999999999s"',
        res.value(),
    )

  def testDynType(self):
    msg = test_all_types_pb.TestAllTypes()
    msg.single_string = "Hey"
    msg.single_double = 3.14
    for item in [
        {"value": True, "type": cel.Type.BOOL},
        {"value": 42, "type": cel.Type.INT},
        {"value": 18446744073709551615, "type": cel.Type.UINT},
        {"value": 6.25, "type": cel.Type.DOUBLE},
        {"value": "foo", "type": cel.Type.STRING},
        {"value": b"foo", "type": cel.Type.BYTES},
        {"value": bytearray("bar", "ascii"), "type": cel.Type.BYTES},
        {
            "value": datetime.datetime(
                2025, 1, 1, tzinfo=datetime.timezone.utc
            ),
            "type": cel.Type.TIMESTAMP,
        },
        {
            "value": datetime.timedelta(seconds=15),
            "type": cel.Type.DURATION,
        },
        {"value": cel.Type.INT, "type": cel.Type.TYPE},
        {
            "value": msg,
            "type": cel.Type("cel.expr.conformance.proto2.TestAllTypes"),
        },
    ]:
      v = item["value"]
      t = item["type"]
      res: cel.Value = self._eval("var_dyn", {"var_dyn": v})
      self.assertEqual(
          res.type(),
          t,
          "For value: " + str(v) + " returned value: " + str(res.value()),
      )

    res = self._eval(
        "var_dyn",
        {"var_dyn": -18446744073709551615},
    )
    self.assertEqual(res.type(), cel.Type.ERROR)
    self.assertIn("out of range for 'var_dyn'", res.value())

    res = self._eval(
        "var_dyn",
        {"var_dyn": 1000000000000000000000000},
    )
    self.assertEqual(res.type(), cel.Type.ERROR)
    self.assertIn("out of range for 'var_dyn'", res.value())

  def testDynType_nonCelType(self):
    class NonCelValue:
      pass

    res = self._eval("var_dyn", {"var_dyn": NonCelValue()})
    self.assertEqual(res.type(), cel.Type.ERROR)
    self.assertIn(
        "Non-CEL value type for 'var_dyn': NonCelValue",
        res.value(),
    )

  def testTypeType(self):
    res: cel.Value = self._eval(
        "type(1)", expected_return_type=cel.Type.Type(cel.Type.INT)
    )
    self.assertEqual(res.type(), cel.Type.TYPE)
    self.assertEqual(res, cel.Type.INT)
    self.assertEqual(cel.Type.INT, res)
    self.assertNotEqual(res, 1)
    self.assertEqual(res.value(), cel.Type.INT)

    res = self._eval(
        "type(int)",
        expected_return_type=cel.Type.Type(cel.Type.Type(cel.Type.INT)),
    )
    self.assertEqual(res.type(), cel.Type.TYPE)
    self.assertEqual(res.value(), cel.Type.TYPE)

    # It's ok to leave cel.TYPE unparameterized
    res = self._eval("type(int)", expected_return_type=cel.Type.TYPE)
    self.assertEqual(res.type(), cel.Type.TYPE)
    self.assertEqual(res.value(), cel.Type.TYPE)

    # If the expected type is parameterized, is_assignable_from takes
    # into account the type's parameterization.
    expr = self.env.compile("type(1)")
    self.assertFalse(
        cel.Type.Type(cel.Type.STRING).is_assignable_from(expr.return_type())
    )

    # When the branches of a conditional produce type values whose parameters
    # are not co-assignable, the checker unifies them to `type(dyn)`.
    expr = self.env.compile("var_bool ? type('a') : type(1)")
    self.assertEqual(expr.return_type(), cel.Type.Type(cel.Type.DYN))
    self.assertFalse(
        cel.Type.Type(cel.Type.STRING).is_assignable_from(expr.return_type())
    )

    res = self._eval(
        "var_bool ? type('a') : type(1)",
        {"var_bool": True},
        expected_return_type=cel.Type.Type(cel.Type.DYN),
    )
    self.assertEqual(res.value(), cel.Type.STRING)

    res = self._eval(
        "var_bool ? type('a') : type(1)",
        {"var_bool": False},
        expected_return_type=cel.Type.Type(cel.Type.DYN),
    )
    self.assertEqual(res.value(), cel.Type.INT)

  def testCelEquals(self):
    # Cross-numeric comparisons work in both == and equals().
    val_int = self._eval("1")
    val_uint = self._eval("1u")
    val_double = self._eval("1.0")
    self.assertEqual(val_int, val_uint)
    self.assertEqual(val_int, val_double)
    self.assertEqual(val_uint, val_double)
    self.assertTrue(val_int.equals(val_uint))
    self.assertTrue(val_int.equals(val_double))
    self.assertTrue(val_uint.equals(val_double))
    self.assertFalse(self._eval("-1").equals(val_uint))

    # Python == compares int vs float exactly, whereas CEL equals() casts
    # int64/uint64 to double (matching CEL's in-language ==).
    exact_int = self._eval("9007199254740993")  # (1 << 53) + 1
    approx_double = self._eval("9007199254740992.0")  # float(1 << 53)
    self.assertNotEqual(exact_int, approx_double)
    self.assertTrue(exact_int.equals(approx_double))

    # NaN is unequal to itself in both Python and CEL.
    nan_val = self._eval("0.0 / 0.0")
    self.assertNotEqual(nan_val, nan_val)
    self.assertFalse(nan_val.equals(nan_val))

    # Containers apply CEL equality recursively to elements/values.
    self.assertTrue(self._eval("[1, 2]").equals(self._eval("[1u, 2.0]")))
    self.assertTrue(self._eval("{'a': 1}").equals(self._eval("{'a': 1.0}")))
    self.assertFalse(self._eval("[1, 2]").equals(self._eval("[1, 3]")))

    # Proto comparisons: == delegates to Python protobuf Message.__eq__ (whose
    # Any handling varies across protobuf runtimes), whereas equals() uses CEL
    # MessageEquals (unpacks Any).
    msg1 = test_all_types_pb.TestAllTypes()
    msg1.single_any.Pack(
        test_all_types_pb.TestAllTypes(single_int32=1, single_string="a")
    )
    msg2 = test_all_types_pb.TestAllTypes()
    msg2.single_any.type_url = msg1.single_any.type_url
    msg2.single_any.value = (
        test_all_types_pb.TestAllTypes(single_string="a").SerializeToString()
        + test_all_types_pb.TestAllTypes(single_int32=1).SerializeToString()
    )
    cel_msg1 = self._eval("var_msg", {"var_msg": msg1})
    cel_msg2 = self._eval("var_msg", {"var_msg": msg2})
    self.assertEqual(cel_msg1, msg1)
    self.assertEqual(cel_msg1 == cel_msg2, msg1 == msg2)
    self.assertTrue(cel_msg1.equals(cel_msg2))

  def testTypeInitSignature(self):
    self.assertEqual(cel.Type("int"), cel.Type.INT)
    self.assertEqual(cel.Type("list<int>"), cel.Type.List(cel.Type.INT))
    self.assertEqual(
        cel.Type("map<string, dyn>"),
        cel.Type.Map(cel.Type.STRING, cel.Type.DYN),
    )
    self.assertEqual(
        cel.Type("cel.expr.conformance.proto2.TestAllTypes"),
        cel.Type("cel.expr.conformance.proto2.TestAllTypes"),
    )
    self.assertTrue(cel.Type.DYN.is_assignable_from(cel.Type.INT))
    self.assertTrue(
        cel.Type.LIST.is_assignable_from(cel.Type.List(cel.Type.INT))
    )
    self.assertFalse(cel.Type.INT.is_assignable_from(cel.Type.DYN))
    self.assertTrue(cel.Type("~T").is_assignable_from(cel.Type("~T")))
    self.assertFalse(cel.Type("~T").is_assignable_from(cel.Type("~U")))
    self.assertFalse(
        cel.Type.TYPE.is_assignable_from(
            cel.Type.AbstractType("optional_type", [cel.Type.INT])
        )
    )
    self.assertTrue(
        cel.Type.AbstractType(
            "optional_type", [cel.Type.INT]
        ).is_assignable_from(
            cel.Type.AbstractType("optional_type", [cel.Type.INT])
        )
    )
    self.assertFalse(
        cel.Type.AbstractType(
            "optional_type", [cel.Type.INT]
        ).is_assignable_from(
            cel.Type.AbstractType("optional_type", [cel.Type.STRING])
        )
    )
    self.assertFalse(
        cel.Type.AbstractType(
            "optional_type", [cel.Type.INT]
        ).is_assignable_from(
            cel.Type.AbstractType("other_type", [cel.Type.INT])
        )
    )

    box_int = cel.Type.AbstractType("my_box", [cel.Type.INT])
    box_dyn = cel.Type.AbstractType("my_box", [cel.Type.DYN])
    other_box_int = cel.Type.AbstractType("other_box", [cel.Type.INT])
    self.assertEqual(cel.Type("my_box<int>"), box_int)
    self.assertEqual(box_int.name(), "my_box<INT>")
    self.assertTrue(box_dyn.is_assignable_from(box_int))
    self.assertTrue(box_int.is_assignable_from(box_int))
    self.assertFalse(other_box_int.is_assignable_from(box_int))
    self.assertTrue(cel.Type.AbstractType("my_box").is_assignable_from(box_int))
    self.assertFalse(
        box_int.is_assignable_from(cel.Type.AbstractType("my_box"))
    )
    self.assertFalse(
        box_int.is_assignable_from(
            cel.Type.AbstractType("my_box", [cel.Type.INT, cel.Type.STRING])
        )
    )
    self.assertEqual(cel.Type("google.protobuf.Timestamp"), cel.Type.TIMESTAMP)
    self.assertEqual(cel.Type("google.protobuf.Duration"), cel.Type.DURATION)

  def testCheckedExprTypeParamReturnType(self):
    checked_expr = checked_pb.CheckedExpr()
    checked_expr.expr.id = 1
    checked_expr.expr.ident_expr.name = "var_tp"
    checked_expr.type_map[1].type_param = "T"
    packed = any_pb.Any()
    packed.Pack(checked_expr)
    expr: cel.Expression = self.env.deserialize(packed.SerializeToString())
    self.assertEqual(expr.return_type(), cel.Type("~T"))

  def testCelExpressionPersistence_checkedExpr(self):
    expr: cel.Expression = self.env.compile("var_msg.single_string")
    as_bytes: bytes = expr.serialize()

    expr = self.env.deserialize(as_bytes)

    msg = test_all_types_pb.TestAllTypes()
    msg.single_string = "Hey!"
    res = expr.eval(self.env.Activation({"var_msg": msg}))
    self.assertEqual(res.value(), "Hey!")

  def testCelExpressionPersistence_uncheckedExpr(self):
    expr: cel.Expression = self.env.compile("runtimely + 2", disable_check=True)
    as_bytes: bytes = expr.serialize()

    expr = self.env.deserialize(as_bytes)

    res = expr.eval(self.env.Activation({"runtimely": 40}))
    self.assertEqual(res.value(), 42)

  def testCelExpressionPersistence_badSerializedFormat(self):
    with self.assertRaises(Exception) as e:
      self.env.deserialize("b'foo'")
    self.assertIn("Cannot parse serialized CEL expression", str(e.exception))

  def testCheckedCelExpression_raises(self):
    with self.assertRaises(Exception) as e:
      self.env.compile("runtimely + 2", disable_check=False)
    self.assertIn("undeclared reference to 'runtimely'", str(e.exception))

  def testUncheckedCelExpression(self):
    expr: cel.Expression = self.env.compile("runtimely + 2", disable_check=True)
    res: cel.Value = expr.eval(self.env.Activation({"runtimely": 40}))
    self.assertEqual(res.value(), 42)

  def testActivationWithArena(self):
    gc.collect()
    arena = cel.Arena()
    self.assertEqual(cel._InternalArena._get_instance_count(), 1)

    msg = test_all_types_pb.TestAllTypes()
    msg.single_string = "Hey"

    expr = self.env.compile(
        "cel.expr.conformance.proto2.TestAllTypes{"
        "single_string: var_msg.single_string}"
    )

    res = expr.eval(self.env.Activation({"var_msg": msg}, arena=arena))

    # Clear out reference to `arena` to test garbage collection.
    arena = None  # pylint: disable=unused-variable

    # The arena should still be retained by "res"
    gc.collect()
    self.assertEqual(cel._InternalArena._get_instance_count(), 1)

    # Continue using `res` - the underlying arena is still available
    self.assertEqual(res.value().single_string, "Hey")

    # `res` was the last thing holding onto `arena`. Clearing it should
    # also release the Arena itself
    res = None  # pylint: disable=unused-variable

    gc.collect()
    self.assertEqual(cel._InternalArena._get_instance_count(), 0)

  def testImplicitActivation(self):
    expr: cel.Expression = self.env.compile("'Hello, ' + var_str")
    res: cel.Value = expr.eval(data={"var_str": "World!"})
    self.assertEqual(res.value(), "Hello, World!")

  def testActivationAndOtherArgs(self):
    expr: cel.Expression = self.env.compile("'Hello, ' + var_str")
    with self.assertRaises(Exception) as e:
      expr.eval(
          self.env.Activation(data={"var_str": "World!"}),
          data={"var_str": "World!"},
      )
    self.assertIn(
        "Cannot provide both activation and any other arguments",
        str(e.exception),
    )

  def testCompilationErrorHandling(self):
    # Check parser error.
    with self.assertRaises(Exception) as e:
      self.env.compile("'Hello,' # 'World!'", disable_check=True)
    if self.options.enable_pratt_parser:
      self.assertIn(
          "1:10: Syntax error: unexpected character\n"
          " | 'Hello,' # 'World!'\n"
          " | .........^",
          str(e.exception),
      )
    else:
      self.assertIn(
          "1:10: Syntax error: token recognition error at: '#'\n "
          "| 'Hello,' # 'World!'\n "
          "| .........^",
          str(e.exception),
      )
      self.assertIn(
          "1:12: Syntax error: extraneous input ''World!'' expecting <EOF>\n "
          "| 'Hello,' # 'World!'\n "
          "| ...........^",
          str(e.exception),
      )

    # Check type-checker error.
    with self.assertRaises(Exception) as e:
      self.env.compile("'Hello,' - 'World!'")
    self.assertIn(
        "<input>:1:10: found no matching overload for '_-_' applied to"
        " '(string, string)'\n "
        "| 'Hello,' - 'World!'\n "
        "| .........^",
        str(e.exception),
    )

  def testErrorHandling(self):
    bad_env = cel.NewEnv(
        _BadDescriptorPool(),
        variables={},
        options=self.options,
    )
    with self.assertRaises(LookupError) as e:
      bad_env.compile("cel.expr.conformance.proto2.TestSomeTypes{}")
    self.assertRegex(
        str(e.exception),
        r"Could not find file containing symbol:.* \[NOT_FOUND\]",
    )

  def testOutOfRangeErrorHandling(self):
    bad_env = cel.NewEnv(
        _OutOfRangeDescriptorPool(),
        variables={},
        options=self.options,
    )
    with self.assertRaises(ValueError) as e:
      bad_env.compile("cel.expr.conformance.proto2.TestSomeTypes{}")
    self.assertRegex(
        str(e.exception),
        r"Out of range error:.* \[OUT_OF_RANGE\]",
    )

  def testDescriptorPoolMissingSerializedPb(self):
    bad_env = cel.NewEnv(
        _MissingSerializedPbPool(),
        variables={},
        options=self.options,
    )
    with self.assertRaises(Exception) as e:
      bad_env.compile("cel.expr.conformance.proto2.TestSomeTypes{}")
    self.assertIn(
        "Python file has no attribute 'serialized_pb'",
        str(e.exception),
    )

  def testDescriptorPoolCorruptedSerializedPb(self):
    bad_env = cel.NewEnv(
        _CorruptedSerializedPbPool(),
        variables={},
        options=self.options,
    )
    with self.assertRaises(Exception) as e:
      bad_env.compile("cel.expr.conformance.proto2.TestSomeTypes{}")
    self.assertIn(
        "Failed to parse descriptor for"
        " cel.expr.conformance.proto2.TestSomeTypes",
        str(e.exception),
    )

  def testProtoMessageToCelValueError(self):
    bad_env = cel.NewEnv(
        _RaisingDescriptorPool(),
        variables={"var_proto": cel.Type.DYN},
        options=self.options,
    )
    expr = bad_env.compile("var_proto", disable_check=True)
    msg = test_all_types_pb.TestAllTypes(single_string="Hey")
    res = expr.eval(data={"var_proto": msg})
    self.assertEqual(res.type(), cel.Type.ERROR)
    self.assertIn("Custom pool error", str(res.value()))

  def testTypeToCelValueError(self):
    bad_env = cel.NewEnv(
        _RaisingDescriptorPool(),
        variables={"var_type": cel.Type.TYPE},
        options=self.options,
    )
    expr = bad_env.compile("var_type", disable_check=True)
    res = expr.eval(
        data={"var_type": cel.Type("cel.expr.conformance.proto2.TestSomeTypes")}
    )
    self.assertEqual(res.type(), cel.Type.ERROR)
    self.assertIn("Custom pool error", str(res.value()))

  def testValueOutlivesExpression(self):
    expr: cel.Expression = self.env.compile("'hello ' + 'world'")
    val: cel.Value = expr.eval()
    del expr
    self.assertEqual(val.value(), "hello world")

    expr = self.env.compile("b'hello'")
    val = expr.eval()
    del expr
    self.assertEqual(val.value(), b"hello")

    expr = self.env.compile("['a', 'b', 'c']")
    val = expr.eval()
    del expr
    self.assertEqual(val.plain_value(), ["a", "b", "c"])

  def testOptionalPythonObject(self):
    none_opt = cel.Optional.none()
    self.assertEqual(none_opt, cel.Optional())
    self.assertFalse(none_opt.has_value())
    self.assertFalse(bool(none_opt))
    self.assertEqual(none_opt.or_value("fallback"), "fallback")
    self.assertEqual(repr(none_opt), "optional.none()")
    with self.assertRaisesRegex(ValueError, r"optional\.none\(\) dereference"):
      none_opt.value()

    int_opt = cel.Optional.of(42)
    self.assertTrue(int_opt.has_value())
    self.assertTrue(bool(int_opt))
    self.assertEqual(int_opt.value(), 42)
    self.assertEqual(int_opt.or_value(0), 42)
    self.assertEqual(repr(int_opt), "optional.of(42)")
    self.assertEqual(int_opt, cel.Optional.of(42))
    self.assertNotEqual(int_opt, cel.Optional.of(43))
    self.assertNotEqual(int_opt, none_opt)
    self.assertNotEqual(int_opt, 42)
    self.assertNotEqual(none_opt, None)  # pylint: disable=g-generic-assert

    false_opt = cel.Optional.of(False)
    self.assertTrue(false_opt.has_value())
    self.assertTrue(bool(false_opt))
    self.assertIs(false_opt.value(), False)

    null_opt = cel.Optional.of(None)
    self.assertTrue(null_opt.has_value())
    self.assertTrue(bool(null_opt))
    self.assertIsNone(null_opt.value())
    self.assertIsNone(null_opt.or_value("fallback"))
    self.assertEqual(null_opt, cel.Optional.of(None))
    self.assertNotEqual(null_opt, none_opt)

    self.assertEqual(cel.Optional[int].__origin__, cel.Optional)

    nan = float("nan")
    nan_opt = cel.Optional.of(nan)
    self.assertNotEqual(nan_opt, nan_opt)
    self.assertNotEqual(nan_opt, cel.Optional.of(float("nan")))

    class RaisingEq:

      def __eq__(self, other: object) -> bool:
        raise RuntimeError("boom")

    with self.assertRaisesRegex(RuntimeError, "boom"):
      _ = cel.Optional.of(RaisingEq()) == cel.Optional.of(RaisingEq())

  def testOptionalType(self):
    self.assertEqual(cel.Type.OPTIONAL, cel.Type.Optional())
    self.assertEqual(cel.Type.OPTIONAL, cel.Type.Optional(cel.Type.DYN))
    self.assertEqual(cel.Type.OPTIONAL, cel.Type("optional_type<dyn>"))
    with self.assertRaisesRegex(
        ValueError, "optional_type expects 1 parameter"
    ):
      cel.Type("optional_type")
    with self.assertRaisesRegex(
        ValueError, "optional_type expects 1 parameter"
    ):
      cel.Type("optional_type<int, string>")
    with self.assertRaisesRegex(
        ValueError, "optional_type expects 1 parameter"
    ):
      cel.Type.AbstractType("optional_type")
    with self.assertRaisesRegex(
        ValueError, "optional_type expects 1 parameter"
    ):
      cel.Type.AbstractType("optional_type", [cel.Type.INT, cel.Type.STRING])
    self.assertEqual(
        cel.Type.Optional(cel.Type.INT), cel.Type("optional_type<int>")
    )
    self.assertEqual(
        cel.Type.Optional(cel.Type.INT),
        cel.Type.AbstractType("optional_type", [cel.Type.INT]),
    )
    self.assertTrue(
        cel.Type.OPTIONAL.is_assignable_from(cel.Type.Optional(cel.Type.INT))
    )
    self.assertTrue(
        cel.Type.Optional(cel.Type.INT).is_assignable_from(
            cel.Type.Optional(cel.Type.INT)
        )
    )
    self.assertFalse(
        cel.Type.Optional(cel.Type.INT).is_assignable_from(
            cel.Type.Optional(cel.Type.STRING)
        )
    )
    self.assertFalse(
        cel.Type.AbstractType("other_type", [cel.Type.INT]).is_assignable_from(
            cel.Type.Optional(cel.Type.INT)
        )
    )

  def testEvalOptional(self):
    res = self._eval(
        "optional.of(42)",
        expected_return_type=cel.Type.Optional(cel.Type.INT),
    )
    self.assertEqual(res.type(), cel.Type.OPTIONAL)
    self.assertEqual(res.plain_value(), cel.Optional.of(42))
    self.assertTrue(res.value().has_value())
    self.assertEqual(res.value().value().type(), cel.Type.INT)
    self.assertEqual(res.value().value().value(), 42)

    res = self._eval("optional.none()", expected_return_type=cel.Type.OPTIONAL)
    self.assertEqual(res.type(), cel.Type.OPTIONAL)
    self.assertEqual(res.plain_value(), cel.Optional.none())
    self.assertEqual(res.value(), cel.Optional.none())

    res = self._eval("optional.of(null)")
    plain_opt = res.plain_value()
    self.assertIsInstance(plain_opt, cel.Optional)
    self.assertEqual(plain_opt, cel.Optional.of(None))
    self.assertIsNone(plain_opt.value())

    res = self._eval("[optional.of(1), optional.none()]")
    self.assertEqual(
        res.plain_value(), [cel.Optional.of(1), cel.Optional.none()]
    )

    res = self._eval(
        "{'present': optional.of('hi'), 'absent': optional.none()}"
    )
    self.assertEqual(
        res.plain_value(),
        {"present": cel.Optional.of("hi"), "absent": cel.Optional.none()},
    )

    res = self._eval(
        "var_opt_int",
        {"var_opt_int": cel.Optional.of(7)},
        expected_return_type=cel.Type.Optional(cel.Type.INT),
    )
    self.assertEqual(res.plain_value(), cel.Optional.of(7))

    res = self._eval(
        "var_opt_int.orValue(99)", {"var_opt_int": cel.Optional.none()}
    )
    self.assertEqual(res.value(), 99)

    res = self._eval("var_dyn", {"var_dyn": cel.Optional.of("abc")})
    self.assertEqual(res.type(), cel.Type.OPTIONAL)
    self.assertEqual(res.plain_value(), cel.Optional.of("abc"))

    res = self._eval("var_opt_int", {"var_opt_int": 42})
    self.assertEqual(res.type(), cel.Type.ERROR)
    self.assertIn(
        "Unexpected value type for 'var_opt_int': int. (Expected"
        " optional_type<INT>)",
        res.value(),
    )

    res = self._eval("var_opt_int", {"var_opt_int": cel.Optional.of("bad")})
    self.assertEqual(res.type(), cel.Type.ERROR)
    self.assertIn(
        "Unexpected value type for 'var_opt_int.value()': str. (Expected INT)",
        res.value(),
    )

    opaque_env = cel.NewEnv(
        variables={
            "var_opt_dyn": cel.Type.OPTIONAL,
            "var_opaque": cel.Type.AbstractType("other_type", [cel.Type.INT]),
        },
        extensions=[ext_optional.ExtOptional()],
        options=self.options,
    )
    dyn_opt_expr = opaque_env.compile("var_opt_dyn")
    res = dyn_opt_expr.eval(
        opaque_env.Activation({"var_opt_dyn": cel.Optional.of(123)})
    )
    self.assertEqual(res.plain_value(), cel.Optional.of(123))

    opaque_expr = opaque_env.compile("var_opaque")
    res = opaque_expr.eval(opaque_env.Activation({"var_opaque": 123}))
    self.assertEqual(res.type(), cel.Type.ERROR)
    self.assertIn("Unimplemented opaque type: other_type", res.value())

  def testOptionalEquals(self):
    opt_42 = self._eval("optional.of(42)")
    opt_43 = self._eval("optional.of(43)")
    opt_none = self._eval("optional.none()")
    opt_null = self._eval("optional.of(null)")

    # Basic optional equality with == and equals().
    self.assertEqual(opt_42, self._eval("optional.of(42)"))
    self.assertEqual(opt_42, cel.Optional.of(42))
    self.assertEqual(cel.Optional.of(42), opt_42)
    self.assertNotEqual(opt_42, opt_43)
    self.assertNotEqual(opt_42, opt_none)
    self.assertNotEqual(opt_42, self._eval("42"))
    self.assertNotEqual(self._eval("42"), opt_42)
    self.assertNotEqual(opt_42, 42)
    self.assertNotEqual(42, opt_42)
    self.assertTrue(opt_42.equals(self._eval("optional.of(42)")))
    self.assertFalse(opt_42.equals(opt_43))
    self.assertFalse(opt_42.equals(opt_none))
    self.assertFalse(opt_42.equals(self._eval("42")))
    self.assertFalse(self._eval("42").equals(opt_42))
    with self.assertRaises(TypeError):
      non_cel_opt: Any = cel.Optional.of(42)
      opt_42.equals(non_cel_opt)

    # Empty and null-holding optionals.
    self.assertEqual(opt_none, self._eval("optional.none()"))
    self.assertEqual(opt_none, cel.Optional.none())
    self.assertEqual(cel.Optional.none(), opt_none)
    self.assertNotEqual(opt_none, opt_null)
    self.assertNotEqual(opt_none, self._eval("null"))
    self.assertNotEqual(self._eval("null"), opt_none)
    self.assertNotEqual(opt_none, None)
    self.assertNotEqual(None, opt_none)
    self.assertTrue(opt_none.equals(self._eval("optional.none()")))
    self.assertFalse(opt_none.equals(opt_null))
    self.assertFalse(opt_none.equals(self._eval("null")))
    self.assertFalse(self._eval("null").equals(opt_none))

    self.assertEqual(opt_null, self._eval("optional.of(null)"))
    self.assertEqual(opt_null, cel.Optional.of(None))
    self.assertEqual(cel.Optional.of(None), opt_null)
    self.assertTrue(opt_null.equals(self._eval("optional.of(null)")))
    self.assertFalse(opt_null.equals(opt_none))
    self.assertFalse(opt_null.equals(self._eval("null")))

    # Cross-numeric, bool-vs-int, and precision differences between == and
    # equals().
    opt_int = self._eval("optional.of(1)")
    opt_uint = self._eval("optional.of(1u)")
    opt_double = self._eval("optional.of(1.0)")
    opt_bool = self._eval("optional.of(true)")
    self.assertEqual(opt_int, opt_uint)
    self.assertEqual(opt_int, opt_double)
    self.assertEqual(opt_uint, opt_double)
    self.assertTrue(opt_int.equals(opt_uint))
    self.assertTrue(opt_int.equals(opt_double))
    self.assertTrue(opt_uint.equals(opt_double))
    self.assertEqual(opt_bool, opt_int)
    self.assertEqual(opt_bool, cel.Optional.of(1))
    self.assertFalse(opt_bool.equals(opt_int))

    exact_int_opt = self._eval("optional.of(9007199254740993)")
    approx_double_opt = self._eval("optional.of(9007199254740992.0)")
    self.assertNotEqual(exact_int_opt, approx_double_opt)
    self.assertTrue(exact_int_opt.equals(approx_double_opt))

    # NaN inside optional is unequal to itself in both Python and CEL.
    nan_opt = self._eval("optional.of(0.0 / 0.0)")
    self.assertNotEqual(nan_opt, nan_opt)
    self.assertNotEqual(nan_opt, self._eval("optional.of(0.0 / 0.0)"))
    self.assertFalse(nan_opt.equals(nan_opt))
    self.assertFalse(nan_opt.equals(self._eval("optional.of(0.0 / 0.0)")))

    # Nested optionals and containers with optionals.
    self.assertEqual(
        self._eval("optional.of(optional.of(1))"),
        self._eval("optional.of(optional.of(1u))"),
    )
    self.assertEqual(
        self._eval("optional.of(optional.of(1))"),
        cel.Optional.of(cel.Optional.of(1)),
    )
    self.assertEqual(
        cel.Optional.of(cel.Optional.of(1)),
        self._eval("optional.of(optional.of(1))"),
    )
    self.assertTrue(
        self._eval("optional.of(optional.of(1))").equals(
            self._eval("optional.of(optional.of(1u))")
        )
    )
    self.assertEqual(
        self._eval("optional.of(optional.of(true))"),
        self._eval("optional.of(optional.of(1))"),
    )
    self.assertFalse(
        self._eval("optional.of(optional.of(true))").equals(
            self._eval("optional.of(optional.of(1))")
        )
    )
    self.assertEqual(
        self._eval("optional.of(optional.none())"),
        cel.Optional.of(cel.Optional.none()),
    )
    self.assertTrue(
        self._eval("optional.of(optional.none())").equals(
            self._eval("optional.of(optional.none())")
        )
    )

    opt_list = self._eval("[optional.of(1), optional.none()]")
    self.assertEqual(opt_list, [cel.Optional.of(1), cel.Optional.none()])
    self.assertEqual([cel.Optional.of(1), cel.Optional.none()], opt_list)
    self.assertTrue(
        opt_list.equals(self._eval("[optional.of(1u), optional.none()]"))
    )
    self.assertFalse(
        self._eval("[optional.of(true)]").equals(self._eval("[optional.of(1)]"))
    )
    self.assertEqual(opt_list.value()[0], cel.Optional.of(1))
    self.assertTrue(opt_list.value()[0].equals(self._eval("optional.of(1u)")))

    opt_map = self._eval("{'a': optional.of(1), 'b': optional.none()}")
    self.assertEqual(
        opt_map, {"a": cel.Optional.of(1), "b": cel.Optional.none()}
    )
    self.assertTrue(
        opt_map.equals(
            self._eval("{'a': optional.of(1.0), 'b': optional.none()}")
        )
    )
    self.assertEqual(opt_map.value()["a"], cel.Optional.of(1))
    self.assertTrue(opt_map.value()["a"].equals(self._eval("optional.of(1u)")))

    self.assertTrue(
        self._eval("optional.of([1, 2])").equals(
            self._eval("optional.of([1u, 2.0])")
        )
    )
    self.assertEqual(self._eval("optional.of([1, 2])"), cel.Optional.of([1, 2]))

    # Proto messages inside optionals.
    msg1 = test_all_types_pb.TestAllTypes()
    msg1.single_any.Pack(
        test_all_types_pb.TestAllTypes(single_int32=1, single_string="a")
    )
    msg2 = test_all_types_pb.TestAllTypes()
    msg2.single_any.type_url = msg1.single_any.type_url
    msg2.single_any.value = (
        test_all_types_pb.TestAllTypes(single_string="a").SerializeToString()
        + test_all_types_pb.TestAllTypes(single_int32=1).SerializeToString()
    )
    opt_msg1 = self._eval("optional.of(var_msg)", {"var_msg": msg1})
    opt_msg2 = self._eval("optional.of(var_msg)", {"var_msg": msg2})
    self.assertEqual(opt_msg1, cel.Optional.of(msg1))
    # == delegates to Python protobuf Message.__eq__ (whose Any handling varies
    # across protobuf runtimes), whereas equals() uses CEL MessageEquals.
    self.assertEqual(opt_msg1 == opt_msg2, msg1 == msg2)
    self.assertTrue(opt_msg1.equals(opt_msg2))
    other_msg = test_all_types_pb.TestAllTypes(single_int32=2)
    opt_other_msg = self._eval("optional.of(var_msg)", {"var_msg": other_msg})
    self.assertNotEqual(opt_msg1, opt_other_msg)
    self.assertFalse(opt_msg1.equals(opt_other_msg))

    # Error values vs optionals.
    err_val = self._eval("var_bool", {})
    self.assertNotEqual(opt_42, err_val)
    self.assertNotEqual(err_val, opt_42)
    self.assertNotEqual(opt_none, err_val)
    self.assertNotEqual(err_val, opt_none)
    self.assertFalse(opt_42.equals(err_val))
    self.assertFalse(err_val.equals(opt_42))
    self.assertFalse(opt_none.equals(err_val))
    self.assertFalse(err_val.equals(opt_none))
    self.assertEqual(cel.Optional.of(err_val), cel.Optional.of(err_val))
    self.assertNotEqual(
        cel.Optional.of(err_val), cel.Optional.of(err_val.value())
    )

    # Custom matchers via reflected __eq__.
    class _AlwaysEqual:

      def __eq__(self, other: object) -> bool:
        return True

    always_equal = _AlwaysEqual()
    self.assertEqual(opt_42, always_equal)
    self.assertEqual(always_equal, opt_42)
    self.assertEqual(opt_42, cel.Optional.of(always_equal))
    self.assertEqual(cel.Optional.of(always_equal), opt_42)

  def testOptionalWithPythonFunctions(self):
    def show(x: Any) -> str:
      return repr(x)

    def positive_only(n: int) -> cel.Optional[int]:
      return cel.Optional.of(n) if n > 0 else cel.Optional.none()

    def unwrap_or_zero(opt: cel.Optional[int]) -> int:
      return opt.or_value(0)

    env = cel.NewEnv(
        variables={"m": cel.Type.DYN},
        extensions=[ext_optional.ExtOptional()],
        functions=[
            cel.FunctionDecl(
                "show",
                [
                    cel.Overload(
                        "show_any",
                        cel.Type.STRING,
                        [cel.Type("any")],
                        impl=show,
                    )
                ],
            ),
            cel.FunctionDecl(
                "show_dyn",
                [
                    cel.Overload(
                        "show_dyn_ovl",
                        cel.Type.STRING,
                        [cel.Type.DYN],
                        impl=show,
                    )
                ],
            ),
            cel.FunctionDecl(
                "positive_only",
                [
                    cel.Overload(
                        signature="positive_only(int)",
                        return_type=cel.Type.Optional(cel.Type.INT),
                        impl=positive_only,
                    )
                ],
            ),
            cel.FunctionDecl(
                "unwrap_or_zero",
                [
                    cel.Overload(
                        "unwrap_or_zero_opt_int",
                        return_type=cel.Type.INT,
                        parameters=[cel.Type.Optional(cel.Type.INT)],
                        impl=unwrap_or_zero,
                    )
                ],
            ),
        ],
        options=self.options,
    )
    act = env.Activation({"m": {"a": 1}})

    self.assertEqual(
        env.compile("show(m[?'a'])").eval(act).value(), "optional.of(1)"
    )
    self.assertEqual(
        env.compile("show(m[?'missing'])").eval(act).value(), "optional.none()"
    )
    self.assertEqual(
        env.compile("show(optional.of(1))").eval(act).value(), "optional.of(1)"
    )
    self.assertEqual(
        env.compile("show({'k': optional.of(1)})").eval(act).value(),
        "{'k': optional.of(1)}",
    )
    self.assertEqual(
        env.compile("show([optional.of(1), optional.none()])")
        .eval(act)
        .value(),
        "[optional.of(1), optional.none()]",
    )
    self.assertEqual(
        env.compile("show_dyn(optional.of('ok'))").eval(act).value(),
        "optional.of('ok')",
    )
    self.assertEqual(
        env.compile("positive_only(5).orValue(0)").eval(act).value(), 5
    )
    self.assertEqual(
        env.compile("positive_only(-5).orValue(0)").eval(act).value(), 0
    )
    self.assertEqual(
        env.compile("unwrap_or_zero(optional.of(5))").eval(act).value(), 5
    )
    self.assertEqual(
        env.compile("unwrap_or_zero(optional.none())").eval(act).value(), 0
    )
    del act
    del env


class CompatibleNumber:

  def __init__(self, value: str):
    self.value = value

  # Defining __index__ makes this a number type from Python's perspective
  # and also a valid integer for CEL.
  def __index__(self) -> int:
    return int(self.value)


class IncompatibleNumber:

  def __init__(self, value: str):
    self.value = value

  # Defining __int__ makes this a number type from Python's perspective,
  # but without at least __index__, it won't be a valid integer for CEL.
  def __int__(self) -> int:
    return len(self.value)


class _BadDescriptorPool:

  def FindFileContainingSymbol(self, symbol_name: str):  # pylint: disable=invalid-name
    if symbol_name.startswith("cel.expr.conformance"):
      raise LookupError(
          "Could not find file containing symbol: %s" % symbol_name
      )
    raise KeyError(symbol_name)


class _OutOfRangeDescriptorPool:

  def FindFileContainingSymbol(self, symbol_name: str):  # pylint: disable=invalid-name
    if symbol_name.startswith("cel.expr.conformance"):
      raise OverflowError("Out of range error: %s" % symbol_name)
    raise KeyError(symbol_name)


class _MissingSerializedPbPool:

  def FindFileByName(  # pylint: disable=invalid-name,unused-argument
      self, filename: str
  ):
    raise KeyError(filename)

  def FindFileContainingSymbol(  # pylint: disable=invalid-name,unused-argument
      self, symbol_name: str
  ):
    if symbol_name.startswith("cel.expr.conformance"):
      return object()
    raise KeyError(symbol_name)


class _CorruptedSerializedPbPool:

  class _FakeFile:
    serialized_pb = b"corrupted proto descriptor bytes"

  def FindFileContainingSymbol(  # pylint: disable=invalid-name,unused-argument
      self, symbol_name: str
  ):
    if symbol_name.startswith("cel.expr.conformance"):
      return self._FakeFile()
    raise KeyError(symbol_name)


class _RaisingDescriptorPool:

  def FindFileContainingSymbol(self, symbol_name: str):  # pylint: disable=invalid-name
    if symbol_name.startswith("cel.expr.conformance"):
      raise RuntimeError("Custom pool error: %s" % symbol_name)
    raise KeyError(symbol_name)


class CelWithoutProtoSupportTest(absltest.TestCase):
  """Test that the environment can be created without proto support."""

  def setUp(self):
    super().setUp()
    self.msg = test_all_types_pb.TestAllTypes()
    self.msg.single_string = "Hey"

    # "Unimport" any google.protobuf modules if they are already imported.
    for module_name in list(sys.modules):
      if module_name.startswith("google.protobuf"):
        del sys.modules[module_name]

    # Make it impossible to import descriptor_pool.
    class UnluckyFinder(importlib.abc.MetaPathFinder):

      def find_spec(self, fullname, unused_path, unused_target=None):
        if fullname.startswith("google.protobuf."):
          raise ImportError("Not found")
        return None

    sys.meta_path.insert(0, UnluckyFinder())

  def tearDown(self):
    # Remove the unlucky finder from the meta path.
    sys.meta_path.pop(0)
    super().tearDown()

  def testEvalWithNonProtoTypes(self):
    cel_env: cel.Env = cel.NewEnv(
        descriptor_pool=None,
        variables={
            "var_str": cel.Type.STRING,
            "var_map": cel.Type.Map(cel.Type.STRING, cel.Type.STRING),
            "var_list": cel.Type.List(cel.Type.STRING),
        },
    )
    data: dict[str, Any] = {
        "var_str": "foo",
        "var_map": {"key": "bar"},
        "var_list": ["foo", "bar", "baz"],
    }
    res: cel.Value = cel_env.compile("var_str").eval(data=data)
    self.assertEqual(res.value(), "foo")

    res = cel_env.compile("var_map['key']").eval(data=data)
    self.assertEqual(res.value(), "bar")

    res = cel_env.compile("var_list[2]").eval(data=data)
    self.assertEqual(res.value(), "baz")

  def testErrorOnProtoAccess(self):
    cel_env: cel.Env = cel.NewEnv(
        descriptor_pool=None,
        variables={
            "var_proto": cel.Type.DYN,
        },
    )
    res: cel.Value = cel_env.compile("var_proto.single_string").eval(
        data={"var_proto": self.msg}
    )
    self.assertEqual(res.type(), cel.Type.ERROR)
    self.assertIn(
        "Descriptor not found for message type"
        " 'cel.expr.conformance.proto2.TestAllTypes'",
        str(res.value()),
    )

    with self.assertRaises(Exception) as e:
      cel_env.compile(
          "cel.expr.conformance.proto2.TestAllTypes{single_string: 'hello'}"
      ).eval()
    self.assertIn(
        "undeclared reference to 'cel.expr.conformance.proto2.TestAllTypes'",
        str(e.exception),
    )

  def testErrorOnProtoCreation(self):
    cel_env: cel.Env = cel.NewEnv(
        descriptor_pool=None,
        variables={
            "var_proto": cel.Type.DYN,
        },
    )
    # Disable type checking to allow the compilation to succeed.
    expr: cel.Expression = cel_env.compile(
        "cel.expr.conformance.proto2.TestAllTypes{single_string: 'hello'}",
        disable_check=True,
    )

    with self.assertRaises(Exception) as e:
      expr.eval()
    self.assertIn(
        "Invalid struct creation: missing type info for"
        " 'cel.expr.conformance.proto2.TestAllTypes'",
        str(e.exception),
    )


class CelTest(_CelTestBase):
  # Default options.
  pass


class CelAntlrParserTest(_CelTestBase):
  options = cel.Options(enable_pratt_parser=False)


class CelComprehensionMaxIterationsTest(absltest.TestCase):

  def test_default_limit(self):
    env = cel.NewEnv(variables={"items": cel.Type.List(cel.Type.INT)})
    self.assertEqual(env.options().comprehension_max_iterations, 10000)
    with self.assertRaisesRegex(RuntimeError, "Iteration budget exceeded"):
      env.compile("items.all(x, items.all(y, true))").eval(
          data={"items": list(range(105))}
      )

  def test_custom_limit_exceeded(self):
    env = cel.NewEnv(
        variables={"items": cel.Type.List(cel.Type.INT)},
        options=cel.Options(comprehension_max_iterations=5),
    )
    ok_res = env.compile("items.map(x, x + 1)").eval(
        data={"items": [1, 2, 3, 4]}
    )
    self.assertEqual(ok_res.value(), [2, 3, 4, 5])

    with self.assertRaisesRegex(RuntimeError, "Iteration budget exceeded"):
      env.compile("items.map(x, x + 1)").eval(data={"items": [1, 2, 3, 4, 5]})

  def test_zero_disables_limit(self):
    env = cel.NewEnv(
        variables={"items": cel.Type.List(cel.Type.INT)},
        options=cel.Options(comprehension_max_iterations=0),
    )
    res = env.compile("items.all(x, items.all(y, true))").eval(
        data={"items": list(range(105))}
    )
    self.assertEqual(res.type(), cel.Type.BOOL)
    self.assertTrue(res.value())

  def test_negative_limit_raises(self):
    env = cel.NewEnv(options=cel.Options(comprehension_max_iterations=-1))
    with self.assertRaisesRegex(
        Exception, "comprehension_max_iterations must be >= 0"
    ):
      env.compile("1 + 1").eval()


if __name__ == "__main__":
  absltest.main()
