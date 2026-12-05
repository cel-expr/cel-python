# Copyright 2026 Google LLC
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

"""Tests for partial evaluation with unknowns in cel-python."""

import gc
import types

from absl.testing import absltest
from absl.testing import parameterized
from cel.expr.conformance.proto2 import test_all_types_pb2 as test_all_types_pb
from cel_expr_python import cel
from cel_expr_python import leak_check
from cel_expr_python.ext import ext_optional


@leak_check.leak_checked
class CelUnknownsTest(parameterized.TestCase):

  def setUp(self):
    super().setUp()
    self._expensive_calls = 0

    def expensive(name: str) -> bool:
      self._expensive_calls += 1
      if name == "unknown":
        raise cel.UnknownFunctionResultError("expensive not ready")
      return name == "admin"

    self.env = cel.NewEnv(
        variables={
            "x": cel.Type.BOOL,
            "y": cel.Type.BOOL,
            "unk_int": cel.Type.INT,
            "user": cel.Type("cel.expr.conformance.proto2.TestAllTypes"),
            "users": cel.Type.List(
                cel.Type("cel.expr.conformance.proto2.TestAllTypes")
            ),
            "str_map": cel.Type.Map(cel.Type.STRING, cel.Type.STRING),
            "int_map": cel.Type.Map(cel.Type.INT, cel.Type.STRING),
            "uint_map": cel.Type.Map(cel.Type.UINT, cel.Type.STRING),
            "bool_map": cel.Type.Map(cel.Type.BOOL, cel.Type.STRING),
            "int_list": cel.Type.List(cel.Type.INT),
            "opt_int": cel.Type.Optional(cel.Type.INT),
        },
        extensions=[ext_optional.ExtOptional()],
        functions=[
            cel.FunctionDecl(
                "expensive",
                [
                    cel.Overload(
                        "expensive_string",
                        return_type=cel.Type.BOOL,
                        parameters=[cel.Type.STRING],
                        impl=expensive,
                    )
                ],
            ),
            cel.FunctionDecl(
                "lazy_check",
                [
                    cel.Overload(
                        "lazy_check_string",
                        return_type=cel.Type.BOOL,
                        parameters=[cel.Type.STRING],
                    )
                ],
            ),
        ],
        options=cel.Options(enable_unknowns=True),
    )

  def tearDown(self):
    super().tearDown()
    gc.collect()
    self.assertEqual(cel._InternalArena._get_instance_count(), 0)

  def test_match_type_and_exception(self):
    self.assertNotEqual(cel.MatchType.NONE, cel.MatchType.PARTIAL)
    self.assertNotEqual(cel.MatchType.PARTIAL, cel.MatchType.FULL)
    self.assertNotEqual(cel.MatchType.NONE, cel.MatchType.FULL)
    self.assertTrue(issubclass(cel.UnknownFunctionResultError, Exception))
    self.assertEqual(cel.UnknownFunctionResultError.__module__, cel.__name__)
    self.assertEqual(
        cel.UnknownFunctionResultError.__name__, "UnknownFunctionResultError"
    )

  def test_attribute_and_pattern_builders(self):
    base_attr = cel.Attribute("user")
    nested_attr = base_attr.qual_int(3).qual_string("email")
    self.assertEqual(str(base_attr), "user")
    self.assertEqual(str(nested_attr), "user[3].email")
    self.assertEqual(repr(nested_attr), "Attribute('user[3].email')")

    base_pat = cel.AttributePattern("user")
    wild_pat = base_pat.qual_wildcard().qual_string("email")
    self.assertEqual(str(base_pat), "user")
    self.assertEqual(str(wild_pat), "user.*.email")
    self.assertEqual(repr(wild_pat), "AttributePattern('user.*.email')")

    special_attr = (
        cel.Attribute("headers")
        .qual_string("content-type")
        .qual_uint(1)
        .qual_bool(True)
    )
    self.assertEqual(str(special_attr), 'headers["content-type"][1u][true]')

    with self.assertRaises(ValueError):
      cel.Attribute("")
    with self.assertRaises(ValueError):
      cel.AttributePattern("")

  def test_attribute_and_pattern_type_validation(self):
    for ctor in (cel.Attribute, cel.AttributePattern):
      for bad_var in (b"x", b"\xff", bytearray(b"x"), 123):
        with self.assertRaises(TypeError):
          ctor(bad_var)  # type: ignore[arg-type]
      with self.assertRaises(UnicodeEncodeError):
        ctor("\ud800")

    attr = cel.Attribute("x")
    pat = cel.AttributePattern("x")
    for builder in (attr, pat):
      for bad_str in (b"x", b"\xff", bytearray(b"x"), 123):
        with self.assertRaises(TypeError):
          builder.qual_string(bad_str)  # type: ignore[arg-type]
      with self.assertRaises(UnicodeEncodeError):
        builder.qual_string("\ud800")

      with self.assertRaises(TypeError):
        builder.qual_int(True)
      with self.assertRaises(TypeError):
        builder.qual_int("1")  # type: ignore[arg-type]
      with self.assertRaises(OverflowError):
        builder.qual_int(1 << 63)

      with self.assertRaises(TypeError):
        builder.qual_uint(False)
      with self.assertRaises(TypeError):
        builder.qual_uint("1")  # type: ignore[arg-type]
      with self.assertRaises(ValueError):
        builder.qual_uint(-1)
      with self.assertRaises(OverflowError):
        builder.qual_uint(1 << 64)

      with self.assertRaises(TypeError):
        builder.qual_bool(1)  # type: ignore[arg-type]

  def test_attribute_equality_and_hashing(self):
    a1 = cel.Attribute("user").qual_int(3).qual_string("email")
    a2 = cel.Attribute("user").qual_int(3).qual_string("email")
    a_uint = cel.Attribute("user").qual_uint(3).qual_string("email")
    a_bool = cel.Attribute("m").qual_bool(True)
    a_int_one = cel.Attribute("m").qual_int(1)
    a_dotted = cel.Attribute("a.b")
    a_nested = cel.Attribute("a").qual_string("b")

    self.assertEqual(a1, a2)
    self.assertEqual(hash(a1), hash(a2))
    self.assertNotEqual(a1, a_uint)
    self.assertNotEqual(a_bool, a_int_one)
    self.assertNotEqual(a_dotted, a_nested)
    self.assertNotEqual(a1, "user[3].email")
    self.assertEqual({a1: "found"}[a2], "found")

    p1 = cel.AttributePattern("user").qual_wildcard().qual_string("email")
    p2 = cel.AttributePattern("user").qual_wildcard().qual_string("email")
    self.assertEqual(p1, p2)
    self.assertNotEqual(p1, cel.AttributePattern("user").qual_wildcard())

  def test_unknowns_disabled_by_default(self):
    def fail_unknown() -> bool:
      raise cel.UnknownFunctionResultError("not enabled")

    disabled_env = cel.NewEnv(
        variables={"x": cel.Type.BOOL},
        functions=[
            cel.FunctionDecl(
                "lazy_fn",
                [
                    cel.Overload(
                        "lazy_fn_void",
                        return_type=cel.Type.BOOL,
                        parameters=[],
                        impl=fail_unknown,
                    )
                ],
            )
        ],
    )
    self.assertFalse(disabled_env.options().enable_unknowns)

    self.assertTrue(
        disabled_env.compile("x").eval(data={"x": True}, unknowns=[]).value()
    )
    empty_act = disabled_env.Activation(data={"x": True}, unknowns=[])
    self.assertTrue(disabled_env.compile("x").eval(empty_act).value())

    with self.assertRaisesRegex(ValueError, "enable_unknowns"):
      disabled_env.compile("x").eval(unknowns=["x"])
    with self.assertRaisesRegex(ValueError, "enable_unknowns"):
      disabled_env.compile("x").eval(data={"x": True}, unknowns=["x"])
    with self.assertRaisesRegex(ValueError, "enable_unknowns"):
      disabled_env.Activation(data={"x": True}, unknowns=["x"])

    enabled_act = self.env.Activation(data={"x": True}, unknowns=["x"])
    with self.assertRaisesRegex(ValueError, "enable_unknowns"):
      disabled_env.compile("x").eval(enabled_act)

    fn_res = disabled_env.compile("lazy_fn()").eval()
    self.assertEqual(fn_res.type(), cel.Type.ERROR)
    self.assertIn("Unknown function result: not enabled", fn_res.value())

  def test_whole_variable_unknown(self):
    expr = self.env.compile("x && y")
    for pattern in ("y", cel.AttributePattern("y")):
      res = expr.eval(data={"x": True}, unknowns=[pattern])
      self.assertEqual(res.type(), cel.Type.UNKNOWN)
      unk = res.value()
      self.assertIsInstance(unk, cel.Unknown)
      self.assertEqual(res.plain_value(), unk)
      self.assertEqual(unk.needed(), ["y"])
      self.assertEqual(repr(unk), "Unknown(y)")
      self.assertEqual(repr(res), "Unknown(y)")
      self.assertEqual(unk.match_attribute("y"), cel.MatchType.FULL)
      self.assertEqual(
          unk.match_attribute(cel.Attribute("y").qual_string("sub")),
          cel.MatchType.FULL,
      )
      self.assertEqual(unk.match_attribute("x"), cel.MatchType.NONE)
      self.assertEqual(unk.match_attribute(""), cel.MatchType.NONE)

  def test_unchecked_expression_with_unknowns(self):
    expr = self.env.compile("x && missing_var", disable_check=True)
    res = expr.eval(data={"x": True}, unknowns=["missing_var"])
    self.assertEqual(res.type(), cel.Type.UNKNOWN)
    self.assertEqual(res.value().needed(), ["missing_var"])

  def test_nested_list_and_proto_field_unknowns(self):
    user_list = [
        test_all_types_pb.TestAllTypes(single_string="a", single_int32=1),
        test_all_types_pb.TestAllTypes(single_string="b", single_int32=2),
        test_all_types_pb.TestAllTypes(single_string="c", single_int32=3),
        test_all_types_pb.TestAllTypes(single_string="d", single_int32=4),
    ]
    expr = self.env.compile("users[3].single_string == 'd'")
    res = expr.eval(
        data={"users": user_list},
        unknowns=[
            cel.AttributePattern("users")
            .qual_int(3)
            .qual_string("single_string")
        ],
    )
    self.assertEqual(res.type(), cel.Type.UNKNOWN)
    unk = res.value()
    self.assertEqual(unk.needed(), ["users[3].single_string"])
    self.assertEqual(unk.match_attribute("users"), cel.MatchType.PARTIAL)
    self.assertEqual(
        unk.match_attribute(cel.Attribute("users").qual_int(3)),
        cel.MatchType.PARTIAL,
    )
    self.assertEqual(
        unk.match_attribute(
            cel.Attribute("users").qual_int(3).qual_string("single_string")
        ),
        cel.MatchType.FULL,
    )
    self.assertEqual(
        unk.match_attribute(
            cel.Attribute("users")
            .qual_int(3)
            .qual_string("single_string")
            .qual_string("sub")
        ),
        cel.MatchType.FULL,
    )
    self.assertEqual(
        unk.match_attribute(
            cel.Attribute("users").qual_int(3).qual_string("single_int32")
        ),
        cel.MatchType.NONE,
    )
    self.assertEqual(
        unk.match_attribute(cel.Attribute("users").qual_int(2)),
        cel.MatchType.NONE,
    )

    known_res = self.env.compile("users[3].single_int32 == 4").eval(
        data={"users": user_list},
        unknowns=[
            cel.AttributePattern("users")
            .qual_int(3)
            .qual_string("single_string")
        ],
    )
    self.assertEqual(known_res.type(), cel.Type.BOOL)
    self.assertTrue(known_res.value())

  def test_map_key_and_wildcard_unknowns(self):
    res = self.env.compile(
        'str_map.foo == "a" && str_map["content-type"] == "b" '
        '&& int_map[7] == "c" && uint_map[7u] == "d" && bool_map[true] == "e"'
    ).eval(
        data={
            "str_map": {"foo": "a", "content-type": "b"},
            "int_map": {7: "c"},
            "uint_map": {7: "d"},
            "bool_map": {True: "e"},
        },
        unknowns=[
            cel.AttributePattern("str_map").qual_string("foo"),
            cel.AttributePattern("str_map").qual_string("content-type"),
            cel.AttributePattern("int_map").qual_int(7),
            cel.AttributePattern("uint_map").qual_uint(7),
            cel.AttributePattern("bool_map").qual_bool(True),
        ],
    )
    self.assertEqual(res.type(), cel.Type.UNKNOWN)
    self.assertEqual(
        res.value().needed(),
        [
            "bool_map[true]",
            "int_map[7]",
            "str_map.foo",
            'str_map["content-type"]',
            "uint_map[7u]",
        ],
    )

    wild_res = self.env.compile('str_map["a"] + str_map["b"]').eval(
        data={"str_map": {"a": "1", "b": "2"}},
        unknowns=[cel.AttributePattern("str_map").qual_wildcard()],
    )
    self.assertEqual(wild_res.type(), cel.Type.UNKNOWN)
    self.assertEqual(wild_res.value().needed(), ["str_map.a", "str_map.b"])

    user_list = [
        test_all_types_pb.TestAllTypes(single_string="a", single_int32=1),
        test_all_types_pb.TestAllTypes(single_string="b", single_int32=2),
        test_all_types_pb.TestAllTypes(single_string="c", single_int32=3),
        test_all_types_pb.TestAllTypes(single_string="ok", single_int32=4),
    ]
    wild_list_unk = self.env.compile(
        "x || users[3].single_string == 'ok'"
    ).eval(
        data={"x": False, "users": user_list},
        unknowns=[cel.AttributePattern("users").qual_wildcard()],
    )
    self.assertEqual(wild_list_unk.type(), cel.Type.UNKNOWN)
    wild_list_val = wild_list_unk.value()
    self.assertEqual(wild_list_val.needed(), ["users[3]"])
    self.assertEqual(
        wild_list_val.match_attribute("users"), cel.MatchType.PARTIAL
    )
    self.assertEqual(
        wild_list_val.match_attribute(cel.Attribute("users").qual_int(3)),
        cel.MatchType.FULL,
    )
    self.assertEqual(
        wild_list_val.match_attribute(
            cel.Attribute("users").qual_int(3).qual_string("single_string")
        ),
        cel.MatchType.FULL,
    )

    wild_elem_unk = self.env.compile("users[0].single_string == 'a'").eval(
        data={"users": user_list},
        unknowns=[cel.AttributePattern("users").qual_int(0).qual_wildcard()],
    )
    self.assertEqual(wild_elem_unk.type(), cel.Type.UNKNOWN)
    self.assertEqual(wild_elem_unk.value().needed(), ["users[0].single_string"])

    wild_other_known = self.env.compile("users[1].single_int32 == 2").eval(
        data={"users": user_list},
        unknowns=[cel.AttributePattern("users").qual_int(0).qual_wildcard()],
    )
    self.assertTrue(wild_other_known.value())

    with self.assertRaisesRegex(
        ValueError, "wildcard qualifier in attribute pattern must be last"
    ):
      self.env.compile("users[0].single_int32 == 1").eval(
          data={"users": user_list},
          unknowns=[
              cel.AttributePattern("users")
              .qual_wildcard()
              .qual_string("single_string")
          ],
      )

  def test_short_circuiting_and_merging(self):
    self.assertFalse(
        self.env.compile("x && y")
        .eval(data={"x": False}, unknowns=["y"])
        .value()
    )
    self.assertFalse(
        self.env.compile("x && y")
        .eval(data={"y": False}, unknowns=["x"])
        .value()
    )
    self.assertTrue(
        self.env.compile("x || y")
        .eval(data={"x": True}, unknowns=["y"])
        .value()
    )
    self.assertTrue(
        self.env.compile("x || y")
        .eval(data={"y": True}, unknowns=["x"])
        .value()
    )
    self.assertEqual(
        self.env.compile("x ? 1 : unk_int")
        .eval(data={"x": True}, unknowns=["unk_int"])
        .value(),
        1,
    )
    self.assertEqual(
        self.env.compile("x ? unk_int : 2")
        .eval(data={"x": False}, unknowns=["unk_int"])
        .value(),
        2,
    )

    merged = self.env.compile("x && y").eval(unknowns=["y", "x"])
    self.assertEqual(merged.type(), cel.Type.UNKNOWN)
    self.assertEqual(merged.value().needed(), ["x", "y"])

  def test_comprehensions_and_optionals_with_unknowns(self):
    self.assertFalse(
        self.env.compile("[1, 2, 3].all(i, i > 10 && x)")
        .eval(unknowns=["x"])
        .value()
    )
    self.assertTrue(
        self.env.compile("[1, 2, 3].exists(i, i == 2 || x)")
        .eval(unknowns=["x"])
        .value()
    )

    all_unk = self.env.compile("[1, 2, 3].all(i, i < unk_int)").eval(
        unknowns=["unk_int"]
    )
    self.assertEqual(all_unk.type(), cel.Type.UNKNOWN)
    self.assertEqual(all_unk.value().needed(), ["unk_int"])

    map_unk = self.env.compile("[1, 2].map(i, i + unk_int)").eval(
        unknowns=["unk_int"]
    )
    self.assertEqual(map_unk.type(), cel.Type.UNKNOWN)
    self.assertEqual(map_unk.value().needed(), ["unk_int"])

    filter_unk = self.env.compile("[1, 2].filter(i, i > unk_int)").eval(
        unknowns=["unk_int"]
    )
    self.assertEqual(filter_unk.type(), cel.Type.UNKNOWN)
    self.assertEqual(filter_unk.value().needed(), ["unk_int"])

    opt_unk = self.env.compile("opt_int.orValue(10)").eval(unknowns=["opt_int"])
    self.assertEqual(opt_unk.type(), cel.Type.UNKNOWN)
    self.assertEqual(opt_unk.value().needed(), ["opt_int"])

    opt_short_circuit = self.env.compile(
        "optional.of(10).orValue(unk_int)"
    ).eval(unknowns=["unk_int"])
    self.assertEqual(opt_short_circuit.value(), 10)

  def test_unknown_function_results(self):
    expr = self.env.compile("expensive('unknown') || x")
    res = expr.eval(data={"x": False})
    self.assertEqual(res.type(), cel.Type.UNKNOWN)
    unk = res.value()
    self.assertTrue(unk.has_function("expensive"))
    self.assertFalse(unk.has_function("other"))
    self.assertEqual(unk.needed(), ["expensive(...)"])

    # Short-circuiting succeeds without invoking unknown error failure.
    self.assertTrue(expr.eval(data={"x": True}).value())

    # Merging attribute and function unknowns.
    merged = self.env.compile("expensive('unknown') && y").eval(unknowns=["y"])
    self.assertEqual(merged.type(), cel.Type.UNKNOWN)
    self.assertTrue(merged.value().has_function("expensive"))
    self.assertEqual(merged.value().match_attribute("y"), cel.MatchType.FULL)
    self.assertEqual(merged.value().needed(), ["expensive(...)", "y"])

    # Late-bound activation function + re-evaluation once cached.
    lazy_expr = self.env.compile("lazy_check('item')")
    cache: dict[str, bool] = {}

    def lazy_impl(key: str) -> bool:
      if key not in cache:
        raise cel.UnknownFunctionResultError("cache miss")
      return cache[key]

    lazy_fn = cel.Function("lazy_check", [cel.Type.STRING], False, lazy_impl)
    first = lazy_expr.eval(functions=[lazy_fn])
    self.assertEqual(first.type(), cel.Type.UNKNOWN)
    self.assertTrue(first.value().has_function("lazy_check"))
    self.assertEqual(first.value().needed(), ["lazy_check(...)"])

    cache["item"] = True
    second = lazy_expr.eval(functions=[lazy_fn])
    self.assertTrue(second.value())

  def test_activation_reuse_and_argument_errors(self):
    act = self.env.Activation(
        data={"x": True},
        unknowns=[cel.AttributePattern("y")],
    )
    self.assertTrue(self.env.compile("x || y").eval(act).value())
    unk_res = self.env.compile("x && y").eval(act)
    self.assertEqual(unk_res.type(), cel.Type.UNKNOWN)
    self.assertEqual(unk_res.value().needed(), ["y"])

    tuple_act = self.env.Activation(data={"x": True}, unknowns=("y",))
    tuple_act_res = self.env.compile("x && y").eval(tuple_act)
    self.assertEqual(tuple_act_res.type(), cel.Type.UNKNOWN)
    self.assertEqual(tuple_act_res.value().needed(), ["y"])

    tuple_eval_res = self.env.compile("x && y").eval(
        data={"x": True}, unknowns=("y",)
    )
    self.assertEqual(tuple_eval_res.type(), cel.Type.UNKNOWN)
    self.assertEqual(tuple_eval_res.value().needed(), ["y"])

    with self.assertRaisesRegex(
        RuntimeError, "Cannot provide both activation and any other arguments"
    ):
      self.env.compile("x").eval(activation=act, unknowns=[])
    for bad_unknowns in (
        "y",
        "secret_var",
        b"y",
        bytearray(b"y"),
        memoryview(b"y"),
        {"y": True},
        types.MappingProxyType({"y": True}),
        123,
    ):
      with self.assertRaises(TypeError):
        self.env.compile("x && y").eval(
            data={"x": True}, unknowns=bad_unknowns  # type: ignore[arg-type]
        )
      with self.assertRaises(TypeError):
        self.env.Activation(
            data={"x": True}, unknowns=bad_unknowns  # type: ignore[arg-type]
        )
    with self.assertRaises(TypeError):
      self.env.compile("x").eval(unknowns=[123])  # type: ignore[list-item]
    with self.assertRaises(ValueError):
      self.env.compile("x").eval(unknowns=[""])

    unk = unk_res.value()
    with self.assertRaises(TypeError):
      unk.match_attribute(123)  # type: ignore[arg-type]

  def test_unknown_equality_and_arena_lifetime(self):
    expr = self.env.compile("x && y")
    res1 = expr.eval(data={"x": True}, unknowns=["y"])
    res2 = expr.eval(data={"x": True}, unknowns=["y"])
    res_other = expr.eval(data={"y": True}, unknowns=["x"])

    self.assertEqual(res1, res2)
    self.assertEqual(res1.value(), res2.value())
    self.assertEqual(res1, res1.value())
    self.assertEqual(res1.value(), res1)
    self.assertNotEqual(res1, res_other)
    self.assertFalse(res1.equals(res2))
    self.assertNotEqual(res1, "y")
    self.assertNotEqual(res1.value(), "y")

    unk = res1.value()
    del res1, res2, res_other
    gc.collect()
    self.assertEqual(cel._InternalArena._get_instance_count(), 1)
    self.assertEqual(unk.needed(), ["y"])
    self.assertEqual(unk.match_attribute("y"), cel.MatchType.FULL)
    del unk
    gc.collect()
    self.assertEqual(cel._InternalArena._get_instance_count(), 0)


if __name__ == "__main__":
  absltest.main()
