from __future__ import annotations

import pytest

from conftest import diagnostics_of, errors_of, warnings_of


def in_main(body: str, extra: str = "") -> str:
    return f"{extra}\nfn main() -> int {{\n{body}\nreturn 0;\n}}"


@pytest.mark.parametrize(
    ("source", "message"),
    [
        (in_main("return y;"), "undefined variable 'y'"),
        (in_main("let x: int = 1; let x: int = 2;"), "'x' is already defined"),
        (in_main("let x: int = 1.5;"), "variable 'x' expects i32, found {float}"),
        (in_main("let b: bool = 1;"), "expects bool, found {integer}"),
        (in_main('let s: str = "a"; let t: str = s + s;'), "can't apply '+' to str and str"),
        (in_main('let ok: bool = "a" == "b";'), "strings can't be compared"),
        (in_main("let x: int = 1; x += 0.5;"), "'x' expects i32, found {float}"),
        (in_main("let b: bool = true; b += 1;"), "'+=' needs numbers"),
        (in_main("if 1 { }"), "if condition must be bool, found {integer}"),
        (in_main("while 0.5 { }"), "while condition must be bool"),
        (in_main("let x: int = -true;"), "unary '-' needs a number"),
        (in_main("let b: bool = !3;"), "unary '!' needs a bool"),
        (in_main("let b: bool = true && 1;"), "can't apply '&&' to bool and {integer}"),
        (in_main("break;"), "'break' outside of a loop"),
        (in_main("continue;"), "'continue' outside of a loop"),
        (in_main("let x: int = f(1);", "fn f(a: int, b: int) -> int { return a; }"), "takes 2 argument(s), 1 given"),
        (in_main("let x: int = g();"), "undefined function 'g'"),
        (in_main("let v: int = 1; let x: int = v();"), "'v' is a variable, not a function"),
        (in_main("let x: int = f;", "fn f() -> int { return 1; }"), "'f' is a function, not a variable"),
        (in_main("f(1.5);", "fn f(a: int) -> void { }"), "argument 1 of 'f' expects i32, found {float}"),
        (in_main("let x: int = 2147483648;"), "integer literal 2147483648 doesn't fit in i32"),
        (in_main('let x: int = int("s");'), "can't convert str to i32"),
        (in_main("let s: str = true++;"), "'++' needs a variable"),
        (in_main("let b: bool = true; b++;"), "'++' needs a number variable"),
        (in_main("let v: void = f();", "fn f() -> void { }"), "can't have type void"),
        ("fn main() -> int { }", "'main' can reach the end without returning a value"),
        ("fn f() -> int { if true { return 1; } }\nfn main() -> int { return 0; }", "'f' can reach the end"),
        ("fn f() -> void { return 1; }\nfn main() -> int { return 0; }", "returns void, so 'return' takes no value"),
        ("fn f() -> int { return; }\nfn main() -> int { return 0; }", "'f' must return a value of type i32"),
        ("fn f() -> int { return 1; }", "no 'main' function"),
        ("fn main(argc: int) -> int { return 0; }", "'main' must be declared as 'fn main() -> int'"),
        ("fn main() -> void { }", "'main' must be declared"),
        ("fn f() -> void { }\nfn f() -> void { }\nfn main() -> int { return 0; }", "'f' is already defined at line 1"),
        ("fn printf() -> void { }\nfn main() -> int { return 0; }", "'printf' is a builtin"),
        ("fn exit() -> void { }\nfn main() -> int { return 0; }", "'exit' is reserved"),
        ("fn f(a: int, a: int) -> void { }\nfn main() -> int { return 0; }", "'a' is already defined"),
        ("let g: int = 1 + 2;\nfn main() -> int { return 0; }", "global must be initialised with a literal"),
        (in_main("printf(1);"), "printf needs a format string"),
        (in_main('printf("%d %d\\n", 1);'), "format string expects 2 argument(s), 1 given"),
        (in_main('printf("%d\\n", 1.5);'), "'%d' expects i32, found f64"),
        (in_main('printf("%f\\n", 1);'), "'%f' expects f64, found i32"),
        (in_main('printf("%s\\n", 1);'), "'%s' expects str, found i32"),
        (in_main('printf("%ld\\n", 1);'), "unsupported printf conversion"),
    ],
)
def test_errors(source: str, message: str) -> None:
    errors = errors_of(source)
    assert any(message in e for e in errors), errors


@pytest.mark.parametrize(
    "source",
    [
        # a loop that never exits counts as returning
        "fn f() -> int { while true { } }\nfn main() -> int { return f(); }",
        "fn f() -> int { for (;;) { } }\nfn main() -> int { return f(); }",
        # if/else that returns on both branches
        "fn f(x: int) -> int { if x > 0 { return 1; } else { return 2; } }\nfn main() -> int { return f(1); }",
        # an inner loop's break doesn't escape the outer infinite loop
        "fn f() -> int { while true { while true { break; } } }\nfn main() -> int { return f(); }",
        # int widens to float wherever a float is expected
        "fn f(x: float) -> float { return x; }\nfn main() -> int { let y: float = f(2) + 1; return int(y); }",
        'fn main() -> int { printf("%*.*f %d %c\\n", 8, 2, 1.0, true, 65); return 0; }',
    ],
)
def test_accepted(source: str) -> None:
    assert errors_of(source) == []


def test_loop_with_break_can_fall_through() -> None:
    src = "fn f() -> int { while true { break; } }\nfn main() -> int { return f(); }"
    assert any("'f' can reach the end" in e for e in errors_of(src))


def test_warnings() -> None:
    assert "unreachable code" in warnings_of(in_main('return 1; printf("x");'))
    assert "expression result is unused" in warnings_of(in_main("1 + 2;"))
    assert warnings_of(in_main("let x: int = 1; x++;")) == []


def test_one_mistake_one_error() -> None:
    # `nope` is undefined; the arithmetic and the let built on it shouldn't add more errors
    assert len(errors_of(in_main("let x: int = nope * 2 + 1;"))) == 1


def test_diagnostic_rendering() -> None:
    source = "fn main() -> int {\n    return 1 + true;\n}\n"
    text = diagnostics_of(source).render(source, "demo.simi")
    assert text.splitlines()[:9] == [
        "error[E0203]: can't apply '+' to {integer} and bool",
        " --> demo.simi:2:14",
        "  |",
        "2 |     return 1 + true;",
        "  |            - ^ ---- bool",
        "  |            | |",
        "  |            | no '+' for {integer} and bool",
        "  |            {integer}",
        "  |",
    ]
