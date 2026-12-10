"""Evaluate extracted parameter conditions with explicit local and global values."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from .model import Case, Expression, Method, PdbError, Value


@dataclass(frozen=True)
class Values:
    local: Mapping[str, int] = field(default_factory=dict[str, int])
    global_: Mapping[str, int] = field(default_factory=dict[str, int])
    shared: Mapping[str, int] = field(default_factory=dict[str, int])

    def evaluate(self, value: Value) -> Value:
        """Resolve a scalar condition; unknown operations and missing inputs are errors."""
        return self._evaluate(value, [65536])

    def _evaluate(self, value: Value, budget: list[int]) -> Value:
        budget[0] -= 1
        if budget[0] < 0:
            raise PdbError("Condition evaluation limit exceeded")
        if not isinstance(value, Expression):
            if isinstance(value, tuple):
                return tuple(self._evaluate(v, budget) for v in value)
            return value
        op, args = value.operation, value.arguments
        if op == "super-global" and len(args) == 1:
            identity = args[0]
            if (
                not isinstance(identity, Expression)
                or identity.operation != "type"
                or len(identity.arguments) != 1
                or not isinstance(identity.arguments[0], str)
            ):
                raise PdbError("Invalid shared parameter lookup")
            key = identity.arguments[0]
            if key not in self.shared:
                raise PdbError(f"Missing shared parameter {key}")
            return self._integer(self.shared[key])
        if op == "conv.i8" and len(args) == 1:
            number = self._integer(self._evaluate(args[0], budget))
            if not -(1 << 63) <= number < 1 << 63:
                raise PdbError("Condition integer conversion overflow")
            return number
        if op == "parameter" and len(args) == 2:
            source, key = args
            if (
                not isinstance(source, Expression)
                or source.operation != "parameter-list"
                or len(source.arguments) != 1
                or not isinstance(key, str)
                or source.arguments[0] not in ("List", "GlobalList")
            ):
                raise PdbError("Invalid parameter condition lookup")
            values = self.local if source.arguments[0] == "List" else self.global_
            if key not in values:
                raise PdbError(f"Missing {source.arguments[0]} parameter {key}")
            number = values[key]
            if isinstance(number, bool):
                raise PdbError(f"Invalid condition value for {key}")
            return number
        if op == "all":
            return all(self._truth(self._evaluate(arg, budget)) for arg in args)
        if op in ("not", "truth") and len(args) == 1:
            truth = self._truth(self._evaluate(args[0], budget))
            return not truth if op == "not" else truth
        if op == "ceq" and len(args) == 2:
            return self._evaluate(args[0], budget) == self._evaluate(args[1], budget)
        if len(args) == 2 and op in {
            "beq",
            "bne.un",
            "bge",
            "bgt",
            "ble",
            "blt",
            "bge.un",
            "bgt.un",
            "ble.un",
            "blt.un",
            "cgt",
            "clt",
            "cgt.un",
            "clt.un",
            "and",
            "or",
            "xor",
        }:
            left = self._integer(self._evaluate(args[0], budget))
            right = self._integer(self._evaluate(args[1], budget))
            if op.endswith(".un"):
                left &= (1 << 64) - 1
                right &= (1 << 64) - 1
            match op.removesuffix(".un"):
                case "beq":
                    return left == right
                case "bne":
                    return left != right
                case "bge":
                    return left >= right
                case "bgt" | "cgt":
                    return left > right
                case "ble":
                    return left <= right
                case "blt" | "clt":
                    return left < right
                case "and":
                    return left & right
                case "or":
                    return left | right
                case "xor":
                    return left ^ right
                case _:
                    pass
        raise PdbError(f"Unsupported parameter condition operation {op}")

    @staticmethod
    def _integer(value: Value) -> int:
        if not isinstance(value, int):
            raise PdbError("Condition requires an integer")
        return value

    @classmethod
    def _truth(cls, value: Value) -> bool:
        return cls._integer(value) != 0

    def case(self, method: Method) -> Case:
        """Select the unique return path without evaluating its effects."""
        if not method.understood:
            issue = method.diagnostics[0]
            raise PdbError(
                f"Incomplete {issue.type_name}.{issue.method} at "
                f"IL_{issue.offset:04X}: {issue.construct}"
            )
        matches = [
            case
            for case in method.cases
            if all(self._truth(self.evaluate(guard)) for guard in case.guards)
        ]
        if len(matches) != 1:
            raise PdbError(
                f"Expected one condition path in {method.name}, got {len(matches)}"
            )
        return matches[0]

    def result(self, method: Method) -> Value:
        """Return a pure condition/property value; effects cannot be silently ignored."""
        case = self.case(method)
        if case.effects:
            raise PdbError(f"Condition {method.name} has unsupported effects")
        return self.evaluate(case.value)
