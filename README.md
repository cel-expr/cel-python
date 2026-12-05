# CEL Python Wrapper (cel-expr-python)

This is a Python wrapper for the CEL C++ implementation.

## Installation

```
pip install cel-expr-python
```

Available on PyPI: https://pypi.org/project/cel-expr-python

## Usage

### Importing CEL module

```python
from cel_expr_python import cel
```

### Creating and configuring CEL environment

To create a CEL environment, you need to define
variable types that can be used in expressions.

```python
cel_env = cel.NewEnv(variables={"x": cel.Type.INT, "y": cel.Type.INT})
```

#### Optional configuration parameters

The `cel.NewEnv` constructor also accepts the following optional parameters:

*   `pool` (`descriptor_pool.DescriptorPool`): The descriptor pool used for
    resolving protobuf message types within CEL expressions. If not provided,
    a default pool (`descriptor_pool.Default()`) is used.
*   `container` (`str` or `cel.ExpressionContainer`): The container name used
    for name resolution. For example,
    if `container` is `"foo.bar"`, then `Baz` will resolve to
    `foo.bar.Baz`.

    You can also pass a `cel.ExpressionContainer` to configure abbreviations
    and aliases:

    ```python
    container = cel.ExpressionContainer(
        name="foo.bar",
        abbreviations=["foo.bar.baz"],
        aliases={"my_alias": "full.name.of.something"}
    )
    cel_env = cel.NewEnv(container=container)
    ```

    *   `abbreviations`: A list of fully qualified names that can be referred
        to by their last component.
    *   `aliases`: A dictionary mapping an alias name to a fully qualified
        name.
*   `extensions` (list): A list of extension objects to load. This can include
    standard extensions (like `math` or `string` libraries) or custom extensions
    defined in Python or C++.

### Compiling expressions

Use the `compile()` method to compile a CEL expression string into a reusable
expression object.

```python
expr = cel_env.compile("x + y > 10")
```

The `expr` object can be serialized into a binary format for persistence and
later deserialized.

```python
serialized_expr = expr.serialize()
# ... can be stored or sent over network ...
deserialized_expr = cel_env.deserialize(serialized_expr)
```

The `compile` method can take an optional `disable_check=True` argument, which
disables type checking until runtime. This could be useful when types of
variables are not known at compile time.

### Evaluation

To evaluate a compiled expression, you need to provide bindings for
variables and then call `eval()`.

you need to create an activation, which
provides bindings for variables, and then call `eval()`.

```python
# Provide variable values in a dictionary and evaluate the expression.
result = expr.eval(data={"x": 7, "y": 4})

# The result is a `CelValue` object, which contains the result's CEL type and
# value.

# Get the result value.
print(f"Result type: {result.type()}")
print(f"Result value: {result.value()}")
```

This will output:

```
Result type: BOOL
Result value: True
```

#### Comparing values

*   `==`: Compares `.value()` using Python equality (except `ERROR` values only
    match equal `ERROR` values).
*   `equals(other)`: Compares two `cel.Value` instances using CEL equality
    (`bool != int`, cross-numeric comparisons, CEL proto equality including
    `Any` unpacking, and `ERROR` returning `False`).

```python
cel_bool = cel_env.compile("true").eval()
cel_int = cel_env.compile("1").eval()

cel_bool == 1                  # True (Python semantics)
cel_bool == cel_int            # True (Python semantics)
cel_bool.equals(cel_int)       # False (CEL semantics)
```

### Using an Activation

The `eval()` function can also be invoked with an `Activation` object that
holds variable bindings and a pointer to an `Arena` (see below).
This is particularly useful when multiple expressions need to be evaluated
with the same set of variable values, such as multiple policies
on the same server request.

```python
expr1 = cel_env.compile("user.role in ['admin', 'owner']")
expr2 = cel_env.compile("user.organization == 'myorg'")

# Provide variable values as an Activation.
activation = cel_env.Activation({"user": user})

# Evaluate the expression.
result1 = expr1.eval(activation)

# Evaluate another expression using the same variable bindings
result2 = expr2.eval(activation)
```

### Using an Arena

The `eval()` function as well as an `Activation` can also take an `Arena`
for memory management during
evaluation. This is a memory optimization technique that allows temporary
C++ objects created during the evaluation to be released as a group. The same
`Arena` can be shared across multiple activations; just keep in mind that none
of the associated objects are released until the last object using the arena is
garbage-collected in Python.

```python
arena = cel.Arena()

activation1 = cel_env.Activation({"x": 7, "y": 4}, arena)
# evaluate some expressions
activation2 = cel_env.Activation({"x": 8, "y": 9}, arena)
# evaluate some more expressions

# Process all results. Note: Don't put CelValues in long-lived data structures
# if you want the arena to be garbage-collected promptly.

# When `arena` and all `CelValue` objects produced with it go out of scope,
# all memory allocated for C++ objects during evaluation will be released.
```

### Working with Protobufs

You can pass protobuf messages as variables to an activation; CEL
expressions can return protobuf messages.

First, ensure your proto messages are available in the descriptor pool used by
`cel.NewEnv`, by importing your proto library in Python:

from cel.expr.conformance.proto2 import test_all_types_pb2 as test_pb

Then declare any variables of message type using `cel.Type` with their fully
qualified name.

```python
# Declare 'msg_var' as a message type.
cel = cel.NewEnv(
    pool,
    variables={
        "msg_var": cel.Type("cel.expr.conformance.proto2.TestAllTypes"),
    },
)
```

Compile an expression that uses message fields:

```python
expr = cel.compile("msg_var.single_int32 == 42")
```

Pass a message in the activation. When passing a message to an activation, use
an instance of the Python proto message class.

```python
my_msg = test_pb.TestAllTypes(single_int32=42)

activation = cel_env.Activation({"msg_var": my_msg})
result = expr.eval(activation)
print(f"Result: {result.value()}")
```

An expression can also return a proto message:

```python
msg_expr = cel_env.compile(
    "cel.expr.conformance.proto2.TestAllTypes{single_int32: 123}"
)
msg_result = msg_expr.eval(activation)
proto_val = msg_result.value()
print(f"Resulting message type: {type(proto_val)}")
print(f"Resulting message value: {proto_val.single_int32}")
```

This will output:

```
Resulting message type: <class '...TestAllTypes'>
Resulting message value: 123
```

### Custom functions

When configuring `cel.Env` you can supply custom functions. For each function
there needs to be a declaration and an implementation. The implementation, which
is a Python function, can be provided either as part of the declaration
or separately.

Let's say we want to be able to invoke this function from CEL expressions:
```python
  def good_time_of_day(ampm, arg):
    if ampm == 'am':
      time_of_day = 'morning'
    else:
      time_of_day = 'afternoon'
    return f"Good {time_of_day}, {arg}"
```

The implementation can be supplied along with the declaration:
```python
  cel_env = cel.NewEnv(functions=[
            cel.FunctionDecl(
                "hello",
                [
                    cel.Overload(
                        "hello(string,string)",
                        return_type=cel.Type.STRING,
                        parameters=[
                            cel.Type.STRING,
                            cel.Type.STRING,
                        ],
                        impl=good_time_of_day,
                    )
                ],
            )
        ])
```

It can also be provided separately in a dictionary that maps overload IDs to
their respective implementations:

```python
  cel_env = cel.NewEnv(functions=[
            cel.FunctionDecl(
                "hello",
                [
                    cel.Overload(
                        "hello(string,string)",
                        return_type=cel.Type.STRING,
                        parameters=[
                            cel.Type.STRING,
                            cel.Type.STRING,
                        ],
                    )
                ],
            )
        ],
        function_impls={
            "hello(string,string)": good_time_of_day,
        })
```

Now that the function implementation is bound to the CEL environment,
we can invoke it from CEL like this:
```python
    result = env.compile("hello('am', 'breakfast is ready!')").eval()
    print(result.value())   # Good morning, breakfast is ready!
    result = env.compile("hello('pm', 'tea is served.')").eval()
    print(result.value())   # Good afternoon, tea is served.
```

### Extensions

#### Standard extensions

Standard extensions are available under `cel_expr_python.ext`.

```python
from cel_expr_python.ext import ext_math

env = cel.NewEnv(pool, extensions=[ext_math.ExtMath()])
expr = env.compile("math.sqrt(4)")
```

#### Working with optional values

When `ext_optional.ExtOptional()` is enabled, CEL `optional_type` values map to
`cel.Optional` (`cel.Optional.of(value)` and `cel.Optional.none()`), and
optional variable/function types can be declared with `cel.Type.Optional(...)`
(or `cel.Type.OPTIONAL` for `optional_type<dyn>`):

```python
env = cel.NewEnv(
    variables={"x": cel.Type.Optional(cel.Type.INT)},
    extensions=[ext_optional.ExtOptional()],
)
res = env.compile("x").eval(data={"x": cel.Optional.of(42)})
opt = res.plain_value()  # cel.Optional.of(42)
print(opt.has_value())   # True
print(opt.value())       # 42
print(opt.or_value(0))   # 42
```

#### Defining a custom extension in Python

You can define custom functions and pass them as an extension.

```python
def my_func_impl(x):
  return x + 1

my_ext = cel.CelExtension(
    "my_extension",
    [
        cel.FunctionDecl(
            "my_func",
            [
                cel.Overload(
                    "my_func_int",
                    cel.Type.INT,
                    [cel.Type.INT],
                    impl=my_func_impl,
                )
            ],
        )
    ],
)

cel_env = cel.NewEnv(pool, extensions=[my_ext])
expr = cel_env.compile("my_func(1)")
```

#### Defining a custom extension in C++

To define a custom extension in C++, define a class extending
`cel_python::CelExtension`. There are two methods you will need to implement:
`GetCompilerLibrary` and `ConfigureRuntime`. The implementations of these
methods use the same API as extensions written for the C++ CEL runtime. In fact,
extensions written for the C++ runtime can be used unchanged with
cel-expr-python - you would just need to write a trivial wrapper class invoking
the registration functions defined by the C++ extension.

This method adds extension function definitions to the provided
`CompilerBuilder`, for example:

```cpp
  cel::CompilerLibrary GetCompilerLibrary() {
    return cel::CompilerLibrary(
        "translate-ext",
        [](cel::TypeCheckerBuilder& checker_builder) -> absl::Status {
          CEL_PYTHON_ASSIGN_OR_RETURN(
              auto func_translate,
              cel::MakeFunctionDecl(
                  "translate",
                  cel::MakeMemberOverloadDecl("translate_inst",
                                              /*return_type=*/cel::StringType(),
                                              /*target=*/cel::StringType(),
                                              /*from_lang=*/cel::StringType(),
                                              /*to_lang=*/cel::StringType())));
          CEL_PYTHON_RETURN_IF_ERROR(
              checker_builder.AddFunction(func_translate));
          return absl::OkStatus();
        });
  }
```

The other method registers the actual implementation
of the extension function with the runtime:

```cpp
absl::Status ConfigureRuntime(cel::RuntimeBuilder& runtime_builder,
                              const cel::RuntimeOptions& opts);
```

For example,

```cpp
static absl::StatusOr<cel::StringValue> Translate(
    const cel::StringValue& text, const cel::StringValue& from_lang,
    const cel::StringValue& to_lang, const proto2::DescriptorPool* absl_nonnull,
    proto2::MessageFactory* absl_nonnull, proto2::Arena* absl_nonnull arena) {
  return cel::StringValue::From("¡Hola Mundo!", arena);
}

absl::Status ConfigureRuntime(cel::RuntimeBuilder& runtime_builder,
                                const cel::RuntimeOptions& opts) override {
    using TranslateFunctionAdapter =
        cel::TernaryFunctionAdapter<absl::StatusOr<StringValue>,
                                      const StringValue&, const StringValue&,
                                      const StringValue&>;
    auto status = TranslateFunctionAdapter::RegisterMemberOverload(
        "translate", &Translate, runtime_builder.function_registry());
    CEL_PYTHON_RETURN_IF_ERROR(status);
    return absl::OkStatus();
}
```

Once you have the custom subclass of `cel_python::CelExtension`, add this line
to turn this class into a Python module:

```cpp
CEL_EXTENSION_MODULE(translation_cel_ext, TranslationCelExtension);
```

To build the Python module, use the `pybind_extension` BUILD rule:

```bazel
pybind_extension(
    name = "translation_cel_ext",
    srcs = ["translation_cel_ext.cc"],
    data = [
        "@cel_expr_python:cel",
    ]
    deps = [
        "@cel_expr_python:cel",
        "@cel_expr_python:cel_extension",
        "@cel_expr_python:status_macros",
        ...
    ],
)
```

Now you can use the extension in cel_expr_python:

```python
import translation_cel_ext

cel_env = cel.NewEnv(variables={},
  extensions=[translation_cel_ext.TranslationCelExtension()])

expr = cel_env.compile("'Hello, world!'.translate('en', 'es')")
```

#### Late-bound extension functions

Sometimes it is required to delay the binding of an extension function
implementation until the runtime. To do this in an extension written in Python,
simply leave the implementation parameter unspecified:

```python

my_ext = cel.CelExtension(
    "my_extension",
    [
        cel.FunctionDecl(
            "my_func",
            [
                cel.Overload(
                    "my_func_int",
                    cel.Type.INT,
                    [cel.Type.INT],
                    # Note: no impl provided here.
                )
            ],
        )
    ],
)
```

If the extension is written in C++, use the `RegisterLazyFunction` function:

```cpp

  absl::Status ConfigureRuntime(cel::RuntimeBuilder& runtime_builder,
                                const cel::RuntimeOptions& opts) override {
    using MyFunctionAdapter =
        cel::UnaryFunctionAdapter<absl::StatusOr<cel::IntValue>,
                                    const cel::IntValue&>;
    CEL_PYTHON_RETURN_IF_ERROR(
        runtime_builder.function_registry().RegisterLazyFunction(
            MyFunctionAdapter::CreateDescriptor(
                "my_func",
                /*receiver_style=*/false)));
    return absl::OkStatus();
  }
```

Now you can bind the function at runtime:

```python
cel_env = cel.NewEnv(variables={}, extensions=[my_ext])
expr = cel_env.compile("my_func(42)")

multiplier = 2
act = cel_env.Activation({}, functions={"my_func": lambda x: x * multiplier})
res = expr.eval(act)
# res.value() == 84
```

### Partial evaluation with unknowns

To evaluate expressions when some inputs or custom function results are not yet
known, enable unknowns on `cel.Options` and pass `unknowns` to
`Env.Activation()` or `Expression.eval()`:

```python
cache = {}

def expensive_check(user_id):
  if user_id not in cache:
    raise cel.UnknownFunctionResultError("cache miss")
  return cache[user_id]

env = cel.NewEnv(
    variables={
        "is_admin": cel.Type.BOOL,
        "user_id": cel.Type.STRING,
        "users": cel.Type.List(
            cel.Type("cel.expr.conformance.proto2.TestAllTypes")
        ),
    },
    functions=[
        cel.FunctionDecl(
            "expensive_check",
            [
                cel.Overload(
                    "expensive_check_string",
                    return_type=cel.Type.BOOL,
                    parameters=[cel.Type.STRING],
                    impl=expensive_check,
                )
            ],
        )
    ],
    options=cel.Options(enable_unknowns=True),
)

expr = env.compile(
    "is_admin || users[3].single_string == 'ok' || expensive_check(user_id)"
)
res = expr.eval(
    data={"is_admin": False, "user_id": "alice", "users": users},
    unknowns=[
        # Matches any element of `users` (wildcard must be the last qualifier).
        cel.AttributePattern("users").qual_wildcard(),
    ],
)

if res.type() == cel.Type.UNKNOWN:
  unk = res.value()
  print(unk.needed())  # ['expensive_check(...)', 'users[3]']
  print(unk.has_function("expensive_check"))  # True
  print(unk.match_attribute("users"))  # MatchType.PARTIAL
  print(
      unk.match_attribute(cel.Attribute("users").qual_int(3))
  )  # MatchType.FULL
  print(
      unk.match_attribute(
          cel.Attribute("users").qual_int(3).qual_string("single_string")
      )
  )  # MatchType.FULL
```
