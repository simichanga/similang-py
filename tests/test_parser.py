from __future__ import annotations

from similang import ast as A
from similang.diagnostics import Diagnostics
from similang.lexer import tokenize
from similang.parser import parse


def parse_ok(source: str) -> A.Program:
    diags = Diagnostics()
    program = parse(tokenize(source, diags), diags)
    assert not diags.items, diags.render(source)
    return program


def parse_errors(source: str) -> list[str]:
    diags = Diagnostics()
    parse(tokenize(source, diags), diags)
    return [d.message for d in diags.errors]


def first_expr(source: str) -> A.Expr:
    fn = parse_ok(f"fn main() -> int {{ return {source}; }}").functions[0]
    ret = fn.body.body[0]
    assert isinstance(ret, A.Return) and ret.value is not None
    return ret.value


def shape(e: A.Expr) -> str:
    """Fully parenthesised form, to check precedence and associativity."""
    match e:
        case A.Binary():
            return f"({shape(e.left)} {e.op} {shape(e.right)})"
        case A.Unary():
            return f"({e.op}{shape(e.operand)})"
        case A.IntLit() | A.FloatLit():
            return str(e.value)
        case A.BoolLit():
            return str(e.value).lower()
        case A.Name():
            return e.name
        case A.Call():
            return f"{e.callee}({', '.join(shape(a) for a in e.args)})"
        case A.Cast():
            return f"{e.target}({shape(e.operand)})"
        case A.IncDec():
            return f"{e.target.name}{e.op}"
    raise AssertionError(type(e))


def test_precedence_and_associativity() -> None:
    assert shape(first_expr("1 + 2 * 3 - 4")) == "((1 + (2 * 3)) - 4)"
    assert shape(first_expr("a - b - c")) == "((a - b) - c)"
    assert shape(first_expr("a < b == c > d")) == "((a < b) == (c > d))"
    assert shape(first_expr("a || b && c")) == "(a || (b && c))"
    assert shape(first_expr("!a && -b < c")) == "((!a) && ((-b) < c))"
    assert shape(first_expr("(1 + 2) * f(3, x)")) == "((1 + 2) * f(3, x))"
    assert shape(first_expr("int(x) + i++")) == "(i32(x) + i++)"


def test_expression_spans_cover_the_whole_expression() -> None:
    e = first_expr("(1 + 2) * f(3)")
    assert isinstance(e, A.Binary)
    # return is at column 20, so the expression starts at column 27
    assert (e.span.col, e.span.length) == (27, 14)
    assert e.op_span.col == 35  # the '*'
    assert (e.left.span.col, e.left.span.length) == (27, 7)  # "(1 + 2)", parentheses included
    assert (e.right.span.col, e.right.span.length) == (37, 4)  # "f(3)"


def test_names_and_types_have_spans() -> None:
    fn = parse_ok("fn pick(x: [int]) -> int { let y: int = 1; return y; }").functions[0]
    assert (fn.name_span.col, fn.name_span.length) == (4, 4)
    assert (fn.ret_span.col, fn.ret_span.length) == (22, 3)
    assert fn.params[0].type_span.length == 5  # "[int]"
    let = fn.body.body[0]
    assert isinstance(let, A.Let)
    assert (let.name_span.length, let.type_span.length) == (1, 3)
    assert fn.body.end_span.col == 54  # the closing brace


def test_word_operators_are_the_symbolic_ones() -> None:
    words = first_expr("a and not b or c")
    assert shape(words) == "((a && (!b)) || c)"
    assert shape(first_expr("a && !b || c")) == shape(words)
    assert isinstance(words, A.Binary) and words.op == "||"  # normalised, whatever was written


def test_missing_return_type_is_reported_and_recovered_from() -> None:
    diags = Diagnostics()
    program = parse(tokenize("fn f(a: int) { }\nfn g() -> int { return 1; }", diags), diags)
    assert [e.message for e in diags.errors] == ["function 'f' needs a return type"]
    assert [fn.name for fn in program.functions] == ["f", "g"]  # parsing carried on
    assert str(program.functions[0].ret) == "void"
    fix = diags.errors[0].suggestions[0]
    assert (fix.replacement, fix.span.length) == (" -> void", 0)


def test_negative_literals_are_folded() -> None:
    e = first_expr("-2147483648")
    assert isinstance(e, A.IntLit) and e.value == -2147483648


def test_else_if_chain() -> None:
    fn = parse_ok("fn main() -> int { if a { } else if b { } else { } return 0; }").functions[0]
    stmt = fn.body.body[0]
    assert isinstance(stmt, A.If)
    assert isinstance(stmt.otherwise, A.If)
    assert isinstance(stmt.otherwise.otherwise, A.Block)


def test_for_header_parts_are_optional() -> None:
    fn = parse_ok("fn main() -> int { for (;;) { break; } for (i = 0; i < 3; i += 1) { } return 0; }").functions[0]
    forever, counted = fn.body.body[0], fn.body.body[1]
    assert isinstance(forever, A.For) and forever.init is forever.cond is forever.step is None
    assert isinstance(counted, A.For)
    assert isinstance(counted.init, A.Assign) and isinstance(counted.step, A.Assign)


def test_function_signature() -> None:
    fn = parse_ok("fn f(a: int, b: float) -> void { }").functions[0]
    assert [(p.name, str(p.ty)) for p in fn.params] == [("a", "i32"), ("b", "f64")]
    assert str(fn.ret) == "void"


def test_recovers_and_reports_every_error() -> None:
    errors = parse_errors(
        """
        fn main() -> int {
            let x: int = ;
            let y int = 2;
            return 0
        }
        fn other() -> void { 1 + ; }
        """
    )
    assert len(errors) == 4, errors
    assert "expected an expression" in errors[0]
    assert "':' and a type" in errors[1]


def test_assignment_needs_a_variable() -> None:
    assert any("must be a variable" in e for e in parse_errors("fn main() -> int { 1 = 2; return 0; }"))


def test_top_level_garbage() -> None:
    assert any(
        "expected 'fn', 'struct', 'enum', 'constraint', 'impl', 'extern', 'export' or 'let'" in e
        for e in parse_errors("return 1;")
    )
