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

load("@rules_python//python:py_test.bzl", "py_test")

package(default_visibility = ["//visibility:private"])

_ALL_TESTS = [
    "@cel_conformance//tests/env:testdata/type_signatures.textproto",
]

_SKIP_TESTS = [
    # Any variables expect google.protobuf.Any messages instead of unpacked
    # messages or primitives.
    "type_signatures/any/any",
    "type_signatures/any/any_alias",
    # Enabling opaque type validation is not yet supported in cel-python.
    "type_signatures/message/unqualified_message_type_with_container",
    # Temporarily skipped while cel-cpp migrates bare `type` and `type<dyn>`
    # to canonical parameterless `type` / `type {}`.
    "type_signatures/type/type",
    # Wrapper variables expect google.protobuf.*Value messages instead of
    # plain primitives or None.
    "type_signatures/wrappers/wrappers",
]

py_test(
    name = "env_conformance_test",
    srcs = ["env_conformance_test.py"],
    data = _ALL_TESTS + [
        "//cel_expr_python:cel",
    ],
    env = {
        "SKIP_TESTS": ",".join(_SKIP_TESTS),
        "TEST_FILES": ",".join(["$(rlocationpath %s)" % t for t in _ALL_TESTS]),
    },
    type_checking = True,
    deps = [
        "//testing:env_suite_py_pb2",
        "//testing:proto2_test_all_types_py_pb2",
        "//testing:proto3_test_all_types_py_pb2",
        "//testing:suite_py_pb2",
        "@com_google_absl_py//absl/testing:absltest",
        "@com_google_cel_spec//proto/cel/expr:checked_py_pb2",
        "@com_google_cel_spec//proto/cel/expr:value_py_pb2",
        "@com_google_protobuf//:protobuf",
        "@com_google_protobuf//:protobuf_python",
        "@pyyaml//:yaml",
        "@rules_python//python/runfiles",
    ] + select({
        "@platforms//os:windows": [],
        "//conditions:default": [
            "//cel_expr_python:cel",
        ],
    }),
)
