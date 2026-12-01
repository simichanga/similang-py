from __future__ import annotations

from similang.sema.base import CheckerBase
from similang.sema.decls import DeclMixin
from similang.sema.escape import EscapeMixin
from similang.sema.exprs import ExprMixin
from similang.sema.generics import GenericMixin
from similang.sema.impls import ImplMixin
from similang.sema.moves import MoveMixin
from similang.sema.operators import OperatorMixin
from similang.sema.stmts import StmtMixin
from similang.sema.transfers import TransferMixin
from similang.sema.variadics import VariadicMixin


class Checker(
    OperatorMixin,
    VariadicMixin,
    EscapeMixin,
    MoveMixin,
    TransferMixin,
    ImplMixin,
    GenericMixin,
    DeclMixin,
    StmtMixin,
    ExprMixin,
    CheckerBase,
):
    """Name resolution and type checking.

    Annotates the tree in place (see ast.py) and reports problems to a
    Diagnostics object. Codegen only runs on a tree that passed this stage.
    The work is split by what is being checked: declarations (decls.py),
    statements (stmts.py) and expressions (exprs.py).
    """
