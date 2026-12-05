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

"""Tests for unknown attribute and pattern types in cel-python."""

import gc

from absl.testing import absltest
from absl.testing import parameterized
from cel_expr_python import cel
from cel_expr_python import leak_check


@leak_check.leak_checked
class CelUnknownsTest(parameterized.TestCase):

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


if __name__ == "__main__":
  absltest.main()
