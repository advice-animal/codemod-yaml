from __future__ import annotations

import ast
import enum
import re
from collections.abc import ItemsView, ValuesView

from typing import (
    Any,
    Iterable,
    Iterator,
    Optional,
    overload,
    SupportsIndex,
    Union,
    TypeVar,
)

from tree_sitter import Node

from .base import Item, YamlStream
from .style import YamlStyle
from .string_repr import safe_plain_repr, safe_dq_repr, safe_sq_repr, unescape_dq, unescape_sq, fold_plain

T = TypeVar("T")


# TODO haven't figured out whether None can be subclassed
class Null(Item):
    def __init__(
        self,
        original: Optional[Node] = None,
        stream: Optional[YamlStream] = None,
        annealed: bool = False,
        raw: Optional[str] = None,
    ):
        super().__init__(original, stream, annealed)
        # The original spelling ("null", "Null", "NULL", "~"), when parsed from
        # a real node. Preserved so a forced re-render of a sibling elsewhere in
        # the same mapping/sequence doesn't normalize this to "~".
        self._raw = raw

    @classmethod
    def from_yaml(cls, node: Node, stream: YamlStream) -> "Null":
        assert node.text is not None
        return cls(
            original=node, stream=stream, annealed=False, raw=node.text.decode("utf-8")
        )

    def to_string(self) -> str:
        return self._raw if self._raw is not None else "~"

    def __hash__(self) -> int:
        return hash(None)

    def __eq__(self, other: object) -> bool:
        return other is None or isinstance(other, Null)

    def __repr__(self) -> str:
        return "None"


class Boolean(Item):
    def __init__(
        self,
        value: bool,
        original: Optional[Node] = None,
        stream: Optional[YamlStream] = None,
        annealed: bool = False,
        raw: Optional[str] = None,
    ) -> None:
        super().__init__(original, stream, annealed)
        self.value = value
        # The original spelling ("true", "True", "TRUE", ...), when parsed from
        # a real node. Preserved so a forced re-render of a sibling elsewhere in
        # the same mapping/sequence doesn't normalize this to lowercase.
        self._raw = raw

    @classmethod
    def from_yaml(cls, node: Node, stream: YamlStream) -> "Boolean":
        assert node.text is not None
        t = node.text.decode("utf-8")
        return cls(
            value=ast.literal_eval(t.capitalize()),
            original=node,
            stream=stream,
            annealed=False,
            raw=t,
        )

    def to_string(self) -> str:
        return self._raw if self._raw is not None else str(self).lower()

    def __bool__(self) -> bool:
        return self.value

    def __nonzero__(self) -> bool:
        return self.value

    def __int__(self) -> int:
        return 1 if self else 0

    def __hash__(self) -> int:
        return hash(self.value)

    def __eq__(self, other: object) -> bool:
        if isinstance(other, bool):
            return other == self.value
        elif isinstance(other, int):
            return other == int(self)
        elif isinstance(other, Boolean):
            return other.value == self.value
        return NotImplemented

    def __repr__(self) -> str:
        return repr(self.value)


class Integer(int, Item):
    def __new__(
        cls,
        value: int,
        original: Optional[Node] = None,
        stream: Optional[YamlStream] = None,
        annealed: bool = False,
    ) -> Integer:
        return int.__new__(cls, value)

    def __init__(
        self,
        value: int,
        original: Optional[Node] = None,
        stream: Optional[YamlStream] = None,
        annealed: bool = False,
    ) -> None:
        super().__init__(original, stream, annealed)

    @classmethod
    def from_yaml(cls, node: Node, stream: YamlStream) -> "Integer":
        assert node.text is not None
        t = node.text.decode("utf-8")
        return cls(
            value=ast.literal_eval(t), original=node, stream=stream, annealed=False
        )

    def to_string(self) -> str:
        return str(self)


class Float(float, Item):
    def __new__(
        cls,
        value: float,
        original: Optional[Node] = None,
        stream: Optional[YamlStream] = None,
        annealed: bool = False,
    ) -> Float:
        return float.__new__(cls, value)

    def __init__(
        self,
        value: float,
        original: Optional[Node] = None,
        stream: Optional[YamlStream] = None,
        annealed: bool = False,
    ) -> None:
        super().__init__(original, stream, annealed)

    @classmethod
    def from_yaml(cls, node: Node, stream: YamlStream) -> Float:
        assert node.text is not None
        t = node.text.decode("utf-8")
        # Special cases: [+-].inf .nan (all case variants per YAML 1.1/1.2)
        t_lower = t.lower()
        if t_lower.endswith(".inf") or t_lower.endswith(".nan"):
            t = t.replace(".", "")
        return cls(value=float(t), original=node, stream=stream, annealed=False)

    def to_string(self) -> str:
        t = str(self)
        if t in ("nan", "inf"):
            return f".{t}"
        elif t == "-inf":
            return f"-.{t[1:]}"
        else:
            return t


class QuoteStyle(enum.IntEnum):
    PLAIN_PREFERRED = 0
    SINGLE_PREFERRED = 1
    DOUBLE_PREFERRED = 2
    PLAIN = 3
    SINGLE = 4
    DOUBLE = 5
    BLOCK = 6


# TODO: Block is only half-implemented today
QUOTE_HIERARCHY = {
    QuoteStyle.PLAIN_PREFERRED: [
        QuoteStyle.PLAIN,
        QuoteStyle.SINGLE,
        QuoteStyle.DOUBLE,
    ],
    QuoteStyle.SINGLE_PREFERRED: [QuoteStyle.SINGLE, QuoteStyle.DOUBLE],
    QuoteStyle.DOUBLE_PREFERRED: [QuoteStyle.DOUBLE, QuoteStyle.SINGLE],
}

PLAIN_STRING_OK = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]*$")


class String(str, Item):
    # TODO decide if the original/stream/annealed default should go in item() instead
    def __new__(
        cls,
        value: str,
        qs: QuoteStyle,
        original: Optional[Node] = None,
        stream: Optional[YamlStream] = None,
        annealed: bool = False,
    ) -> "String":
        return super().__new__(cls, value)

    def __init__(
        self,
        value: str,
        qs: QuoteStyle,
        original: Optional[Node] = None,
        stream: Optional[YamlStream] = None,
        annealed: bool = False,
    ) -> None:
        super().__init__(original, stream, annealed)
        self._qs = qs

    @classmethod
    def from_yaml(
        cls,
        node: Node,
        stream: YamlStream,
        quote_style: QuoteStyle = QuoteStyle.DOUBLE_PREFERRED,
    ) -> "String":
        assert node.text is not None
        text = node.text.decode("utf-8")
        if quote_style == QuoteStyle.PLAIN:
            value = fold_plain(text)
        elif quote_style == QuoteStyle.BLOCK:  # TODO
            value = text[1:].replace("\n", " ").strip()
        elif quote_style == QuoteStyle.SINGLE:
            value = unescape_sq(text)
        else:
            value = unescape_dq(text)
        t = cls(value, quote_style, node, stream, False)
        return t

    def to_string(self) -> str:
        value = str(self)
        # These are output with zero validation; be careful if you set these
        # manually (or better yet, use the _PREFERRED quote styles for ones you
        # construct/modify).
        possibilities = {
            QuoteStyle.PLAIN: safe_plain_repr(value),
            QuoteStyle.DOUBLE: safe_dq_repr(value),
            QuoteStyle.SINGLE: safe_sq_repr(value),
        }
        if self._qs in possibilities and possibilities[self._qs] is not None:
            return possibilities[self._qs]  # type: ignore[return-value]

        # # Remove entries that we think are invalid (we'd prefer to be stricter
        # # than necessary here for now).
        # if not PLAIN_STRING_OK.fullmatch(value):
        #     del possibilities[QuoteStyle.PLAIN]
        # if '"' in value:
        #     del possibilities[QuoteStyle.DOUBLE]
        # if "'" in value or "\\" in value:
        #     del possibilities[QuoteStyle.SINGLE]

        if self._qs in QUOTE_HIERARCHY:
            for p in QUOTE_HIERARCHY[self._qs]:
                if p in possibilities and possibilities[p] is not None:
                    return possibilities[p]  # type: ignore[return-value]
        else:
            for v in possibilities.values():
                if v is not None:
                    return v

        raise ValueError(
            f"Can't find a fallback string for {self!r} using {self._qs!r}"
        )


class BlockItem(Item):
    _multiline: bool
    _prepend_newline = False

    @property
    def start_byte(self) -> int:
        assert self._original is not None
        assert self._stream is not None
        if not self._multiline:
            return super().start_byte

        expected_indent = self._original.start_point.column
        leading_whitespace = self._stream._original_bytes[
            self._original.start_byte - expected_indent : self._original.start_byte
        ]
        p = self._original.start_byte - expected_indent
        assert p == 0 or self._stream._original_bytes[p - 1 : p] == b"\n"
        if leading_whitespace != b" " * expected_indent:
            self._prepend_newline = True
            s = self._original.start_byte
            while self._stream._original_bytes[s - 1 : s] == b" ":
                s -= 1
            return s
        else:
            return self._original.start_byte - expected_indent

    @property
    def end_byte(self) -> int:
        assert self._original is not None
        assert self._stream is not None
        if not self._multiline:
            return super().end_byte

        text = self._original.text
        assert isinstance(text, bytes)

        end_byte = self._original.end_byte
        trailing_newline_pos = self._stream._original_bytes.find(b"\n", end_byte)
        if trailing_newline_pos != -1:
            end_byte = trailing_newline_pos + 1
        return end_byte

    def children(self) -> Iterator[Item]:
        raise NotImplementedError

    def mod_style_for_children(self) -> YamlStyle:
        return self._style

    def cascade_style(self, style: YamlStyle) -> None:
        assert hasattr(self, "_style")
        self._style = style
        # print("Set", type(self), style.base_indent)
        child_style = self.mod_style_for_children()
        for f in self.children():
            # print("  ", type(f))
            if isinstance(f, BlockItem):
                f.cascade_style(child_style)


class Sequence(BlockItem, list[Item]):
    # flow_node > flow_sequence > flow_node > plain_scalar...
    # block_sequence > block_sequence_item > flow_node > $value

    def __init__(
        self,
        value: list[SequenceItem],
        original: Optional[Node],
        stream: Optional[YamlStream],
        annealed: bool,
        multiline: bool,
    ):
        super().__init__(original, stream, annealed)
        if value and not isinstance(value[0], SequenceItem):
            value = [
                SequenceItem(
                    x, original=None, stream=None, annealed=True, multiline=True
                )
                for x in value
            ]
        list.__init__(self, value)
        self._multiline = multiline
        # self._style is really my children's style
        if value:
            assert isinstance(value[-1], SequenceItem)
            if self._multiline:
                self._style = value[-1]._style
            else:
                self._style = YamlStyle()  # prevent inference
        else:
            self._style = YamlStyle()

    @classmethod
    def from_yaml(cls, node: Node, stream: YamlStream) -> "Sequence":
        if node.type == "flow_node":
            value = [
                SequenceItem(
                    value=child,
                    original=child,
                    stream=stream,
                    annealed=False,
                    multiline=False,
                )
                for child in node.children[0].children
                if child.type == "flow_node"
            ]
            return cls(
                value, original=node, stream=stream, annealed=False, multiline=False
            )
        elif node.type == "block_node":
            value = [
                SequenceItem(
                    value=child.children[1],
                    original=child,
                    stream=stream,
                    annealed=False,
                    multiline=True,
                )
                for child in node.children[0].children
                if child.type == "block_sequence_item"
            ]
            return cls(
                value, original=node, stream=stream, annealed=False, multiline=True
            )
        else:
            raise NotImplementedError

    def __hash__(self) -> int:  # type: ignore[override]
        return hash(tuple(self))

    def __eq__(self, other: Any) -> bool:
        try:
            other_len = len(other)
        except TypeError:
            return NotImplemented
        if len(self) != other_len:
            return False
        for a, b in zip(self, other):
            if a != b:
                return False
        return True

    def __iter__(self) -> Iterator[Item]:
        for f in list.__iter__(self):
            yield f.value  # type: ignore[attr-defined]

    def __repr__(self) -> str:
        return "[%s]" % (", ".join(repr(i) for i in self))

    def __contains__(self, value: Any) -> bool:
        for x in self:
            if x == value:
                return True
        return False

    @overload
    def __getitem__(self, index: SupportsIndex, /) -> Item: ...
    @overload
    def __getitem__(self, index: slice, /) -> list[Item]: ...

    def __getitem__(
        self, index: Union[SupportsIndex, slice]
    ) -> Union[Item, list[Item]]:
        if isinstance(index, slice):
            return [v.value for v in list.__getitem__(self, index)]  # type: ignore[attr-defined]
        else:
            return list.__getitem__(self, index).value  # type: ignore[attr-defined,no-any-return]

    @overload
    def __setitem__(self, index: SupportsIndex, value: Item, /) -> None: ...
    @overload
    def __setitem__(self, index: slice, value: Iterable[Item], /) -> None: ...

    def __setitem__(self, index: Union[SupportsIndex, slice], value: Any) -> None:
        if isinstance(index, slice):
            self.anneal()
            new_value = [
                SequenceItem(
                    value=item(v),
                    original=None,
                    stream=None,
                    annealed=True,
                    multiline=self._multiline,
                    style=self._style,
                )
                for v in value
            ]
            list.__setitem__(self, index, new_value)
            self.cascade_style(self._style)
        else:
            seq_item: SequenceItem = list.__getitem__(self, index)  # type: ignore[assignment]
            seq_item.anneal()
            seq_item._value = item(value)
            seq_item.cascade_style(self._style)

    def __delitem__(self, index: Union[SupportsIndex, slice]) -> None:
        self.anneal()
        list.__delitem__(self, index)

    def append(self, value: Any) -> None:
        self.anneal()
        new_item = SequenceItem(
            value=item(value),
            original=None,
            stream=None,
            annealed=True,
            style=self._style,
        )
        new_item.cascade_style(self._style)
        list.append(self, new_item)

    def extend(self, other: Iterable[Any]) -> None:
        self.anneal()
        for x in other:
            self.append(x)

    def anneal(self, initial: bool = True) -> None:
        if self._annealed:
            return

        if initial and self._stream:
            self._stream.edit(self, self)

        # Apply recursively to all children (SequenceItem wrappers, not values).
        for x in list.__iter__(self):
            x.anneal(initial=False)

        self._annealed = True

    def to_string(self) -> str:
        buf = []
        if self._prepend_newline:
            buf.append("\n")
        if not self._multiline:
            buf.append("[")
            for item in self:
                buf.append(item.to_string())
                buf.append(", ")
            if len(self):
                buf.pop()
            buf.append("]")
        else:
            if not len(self):
                buf.append("[]\n")
            else:
                for item in list.__iter__(self):
                    s = item.to_string()
                    buf.append(s)
        if self._multiline and buf[-1][-1:] != "\n":
            buf.append("\n")
        return "".join(buf)

    def children(self) -> Iterator[Item]:
        for x in list.__iter__(self):
            yield x


class SequenceItem(BlockItem):
    def __init__(
        self,
        value: Union[Item, Node],
        original: Optional[Node],
        stream: Optional[YamlStream],
        annealed: bool,
        *,
        multiline: bool = True,
        style: Optional[YamlStyle] = None,
    ):
        super().__init__(original, stream, annealed)
        # Skip the "- " ?
        self._value = value
        self._multiline = multiline
        if original and multiline:
            self._style = self._infer_style()
        else:
            self._style = style or YamlStyle()

    def _infer_style(self) -> YamlStyle:
        assert self._original is not None
        assert self._stream is not None
        # This is the amount of space to the left of "-" regardless of whether
        # it's all whitespace in the case of nested sequences like "- - x"
        expected_indent = self._original.start_point.column

        after_dash = self._stream._original_bytes[
            self._original.children[0].end_byte : self._original.children[1].start_byte
        ]
        if after_dash.startswith(b"\n"):
            after_dash = b" "
        return YamlStyle(
            base_indent=expected_indent,
            sequence_whitespace_after_dash=len(after_dash.decode("utf-8")),
        )

    @property
    def value(self) -> Item:
        if not isinstance(self._value, Item):
            self._value = item(self._value, self._stream)
        return self._value

    @classmethod
    def from_yaml(cls, node: Node, stream: YamlStream) -> "Item":
        raise NotImplementedError

    def anneal(self, initial: bool = True) -> None:
        if self._annealed:
            return

        if initial and self._stream:
            self._stream.edit(self, self)
        self.value.anneal(False)
        self._annealed = True

    def children(self) -> Iterator[Item]:
        yield self.value

    def to_string(self) -> str:
        if not self._multiline:
            return self.value.to_string()

        buf = []
        if self._prepend_newline:
            buf.append("\n")
        v = self.value.to_string()
        buf.append(" " * self._style.base_indent)
        buf.append("-")
        if v.count("\n") > 1:
            buf.append("\n")
        else:
            buf.append(" " * self._style.sequence_whitespace_after_dash)
        buf.append(v)
        if not v.endswith("\n"):
            buf.append("\n")
        return "".join(buf)


def safe_dict_key(x: Item) -> Item:
    try:
        hash(x)
    except TypeError:
        # TODO surrogate
        return item(x.to_string())
    else:
        return x


class Mapping(dict[Item, Item], BlockItem):
    # block_mapping > block_mapping_pair > key/value flow_node/block_node > $value

    def __new__(
        cls,
        value: dict[Item, Union[MappingPair, FlowMappingPair]],
        original: Optional[Node],
        stream: Optional[YamlStream],
        annealed: bool,
        multiline: bool,
    ) -> "Mapping":
        return dict.__new__(cls, value)

    def __init__(
        self,
        value: dict[Item, Union[MappingPair, FlowMappingPair]],
        original: Optional[Node],
        stream: Optional[YamlStream],
        annealed: bool,
        multiline: bool,
    ) -> None:
        BlockItem.__init__(self, original, stream, annealed)
        self._multiline = multiline
        if not original:
            if value and not isinstance(list(value.values())[-1], MappingPair):
                value = {
                    item(k): MappingPair(
                        item(k), item(v), original=None, stream=None, annealed=True
                    )
                    for k, v in value.items()
                }

        # Really my childrens' style
        if self._multiline and value:
            self._style = list(value.values())[-1]._style  # type: ignore[union-attr]
        else:
            self._style = YamlStyle()  # prevent inference

        for k, v in value.items():
            dict.__setitem__(self, k, v)

    @classmethod
    def from_yaml(cls, node: Node, stream: YamlStream) -> "Mapping":
        if node.children[0].type == "block_mapping":
            children = [
                MappingPair.from_yaml(node=child, stream=stream)
                for child in node.children[0].children
                if child.type == "block_mapping_pair"
            ]
            return cls(
                {safe_dict_key(child.key): child for child in children},
                original=node,
                stream=stream,
                annealed=False,
                multiline=True,
            )
        elif node.children[0].type == "flow_mapping":
            flow_children = [
                FlowMappingPair.from_yaml(node=child, stream=stream)
                for child in node.children[0].children
                if child.type in ("flow_pair", "flow_node")
            ]
            return cls(
                {safe_dict_key(child.key): child for child in flow_children},
                original=node,
                stream=stream,
                annealed=False,
                multiline=False,
            )
        else:
            raise NotImplementedError

    def children(self) -> Iterator[Item]:
        # Internal traversal needs the pairs, including their keys and style.
        yield from dict.values(self)

    def anneal(self, initial: bool = True) -> None:
        if self._annealed:
            return

        if initial and self._stream:
            self._stream.edit(self, self)

        for item in self.children():
            item.anneal(initial=False)

        self._annealed = True

    def to_string(self) -> str:
        buf = []
        if not self._multiline:
            buf.append("{")
            for k, pair in dict.items(self):
                if len(buf) > 1:
                    buf.append(", ")
                buf.append(pair.to_string())
            buf.append("}")
        else:
            if len(self):
                if self._prepend_newline:
                    buf.append("\n")
                for k, pair in dict.items(self):
                    buf.append(pair.to_string())
            else:
                buf.append("{}")
            if buf[-1][-1:] != "\n":
                buf.append("\n")
        return "".join(buf)

    # TODO other dict methods, like setdefault, get, etc

    def __contains__(self, key: Any) -> bool:
        return dict.__contains__(self, item(key))  # type: ignore[operator]

    def __getitem__(self, key: Any) -> Item:
        return dict.__getitem__(self, item(key)).value  # type: ignore[attr-defined, no-any-return]

    # The ABC views use __getitem__ instead of exposing the stored pairs.
    def items(self) -> ItemsView[Item, Item]:  # type: ignore[override]
        return ItemsView(self)

    def values(self) -> ValuesView[Item]:  # type: ignore[override]
        return ValuesView(self)

    def __setitem__(self, key: Any, value: Any) -> None:
        key = item(key)
        pair: Optional[MappingPair] = dict.get(self, key, None)  # type: ignore[misc]
        if pair is not None and self._stream and not self._annealed:
            pair.anneal()
            pair._value = item(value)
            if isinstance(pair, MappingPair):
                pair.cascade_style(pair._style)
            elif isinstance(pair, FlowMappingPair):
                pair._valueless = False
            return
        else:
            self.anneal()
            if self._multiline:
                pair = MappingPair(
                    key,
                    item(value),
                    original=None,
                    stream=self._stream,
                    annealed=True,
                )
                pair.cascade_style(self._style)
                dict.__setitem__(self, key, pair)
            else:
                flow_pair = FlowMappingPair(
                    key,
                    item(value),
                    original=None,
                    stream=self._stream,
                    annealed=True,
                )
                dict.__setitem__(self, key, flow_pair)

    def __delitem__(self, key: Any) -> None:
        key = item(key)
        pair = dict.get(self, key, None)
        if pair is None:
            raise KeyError(key)
        if self._stream and not self._annealed:
            self._stream.edit(pair, None)
        else:
            self.anneal()
        dict.__delitem__(self, key)

    @overload
    def get(self, key: Item) -> Optional[Item]: ...
    @overload
    def get(self, key: Item, default: Union[Item, T]) -> Union[Item, T]: ...

    def get(self, key: Any, default: Any = None) -> Any:
        try:
            return self[key]
        except KeyError:
            return default

    _MISSING: Any = object()

    @overload
    def pop(self, key: Item) -> Item: ...
    @overload
    def pop(self, key: Item, default: Item) -> Item: ...
    @overload
    def pop(self, key: Item, default: T) -> Union[Item, T]: ...

    def pop(self, key: Any, default: Any = _MISSING) -> Any:
        if key in self:
            rv = self[key]
            del self[key]
            return rv
        elif default is Mapping._MISSING:
            raise KeyError(key)
        else:
            return default

    def setdefault(self, key: Any, default: Any) -> Any:
        if key not in self:
            self[key] = default
        return self[key]


class FlowMappingPair(Item):
    def __init__(
        self,
        key: Item,
        value: Union[Item, Node],
        original: Optional[Node],
        stream: Optional[YamlStream],
        annealed: bool,
        valueless: bool = False,
    ):
        super().__init__(original, stream, annealed)
        self._key = key
        self._value = value
        self._multiline = False
        self._valueless = valueless

    @classmethod
    def from_yaml(cls, node: Node, stream: YamlStream) -> "FlowMappingPair":
        value: Union[Item, Node]
        valueless = False
        if node.type == "flow_node":
            key = node
            value = item(None)
            valueless = True
        else:
            children = [child for child in node.children if child.type == "flow_node"]
            if len(children) == 1:
                key = children[0]
                value = item(None)
                valueless = True
            else:
                assert len(children) == 2
                key, value = children
        return cls(
            item(key, stream=stream),
            value,
            original=node,
            stream=stream,
            annealed=False,
            valueless=valueless,
        )

    @property
    def key(self) -> Item:
        return self._key

    @property
    def value(self) -> Item:
        if not isinstance(self._value, Item):
            self._value = item(self._value, self._stream)
        return self._value

    # TODO decide if initial makes sense here
    def anneal(self, initial: bool = True) -> None:
        if self._annealed:
            return

        if initial and self._stream:
            self._stream.edit(self, self)

        self.key.anneal(False)
        self.value.anneal(False)

        self._annealed = True

    def to_string(self) -> str:
        if self._valueless:
            return self.key.to_string()
        else:
            return f"{self.key.to_string()}: {self.value.to_string()}"


class MappingPair(BlockItem):
    def __init__(
        self,
        key: Item,
        value: Union[Item, Node],
        original: Optional[Node],
        stream: Optional[YamlStream],
        annealed: bool,
        style: Optional[YamlStyle] = None,
    ):
        super().__init__(original, stream, annealed)
        self._key = key
        self._value = value
        self._multiline = True
        if original:
            self._style = self._infer_style()
        else:
            self._style = style or YamlStyle()

    def _infer_style(self) -> YamlStyle:
        assert self._original is not None
        assert self._stream is not None
        expected_indent = self._original.start_point.column
        # leading_whitespace = self._stream._original_bytes[
        #     self._original.start_byte - expected_indent : self._original.start_byte
        # ]
        # assert leading_whitespace == b" " * expected_indent, repr(leading_whitespace)
        before_colon = self._stream._original_bytes[
            self._original.children[0].end_byte : self._original.children[1].start_byte
        ]
        # 3 because key, ":", value
        if len(self._original.children) >= 3:
            tmp = self._stream._original_bytes[
                self._original.children[1].end_byte : self._original.children[
                    2
                ].start_byte
            ]
            after_colon = tmp.split(b"\n")[0]
            on_next_line = tmp[:-1].count(b"\n") > 0
            if on_next_line:
                next_line_indent = len(tmp.split(b"\n")[-1]) - expected_indent
            else:
                next_line_indent = 2  # leave default
        else:
            # implicit null
            after_colon = b" "
            on_next_line = False
            next_line_indent = 2  # leave default

        return YamlStyle(
            base_indent=expected_indent,
            mapping_whitespace_before_colon=len(before_colon.decode("utf-8")),
            mapping_flow_space_after_colon=len(after_colon.decode("utf-8")),
            mapping_flow_on_next_line=on_next_line,
            mapping_next_line_indent=next_line_indent,
        )

    @classmethod
    def from_yaml(cls, node: Node, stream: YamlStream) -> "MappingPair":
        value: Union[Item, Node]
        children = [
            child
            for child in node.children
            if child.type in ("block_node", "flow_node")
        ]
        if len(children) == 1:
            key = children[0]
            # Constructed directly (not via item()) so a forced anneal renders
            # this as "key: " rather than "key: ~" -- item(None) elsewhere
            # (e.g. mapping["k"] = None) still defaults to "~".
            value = Null(raw="")
        else:
            assert len(children) == 2
            key, value = children
        return cls(
            item(key, stream=stream),
            value,
            original=node,
            stream=stream,
            annealed=False,
        )

    @property
    def key(self) -> Item:
        return self._key

    @property
    def value(self) -> Item:
        if not isinstance(self._value, Item):
            self._value = item(self._value, self._stream)
        return self._value

    # TODO decide if initial makes sense here
    def anneal(self, initial: bool = True) -> None:
        if self._annealed:
            return

        if initial and self._stream:
            self._stream.edit(self, self)

        self.key.anneal(False)
        self.value.anneal(False)

        self._annealed = True

    def mod_style_for_children(self) -> YamlStyle:
        return self._style.indent()

    def children(self) -> Iterator[Item]:
        if isinstance(self.value, BlockItem):
            yield self.value

    def to_string(self) -> str:
        k = self.key.to_string()
        v = self.value.to_string()
        buf = []
        if self._prepend_newline:
            buf.append("\n")
        buf.append(" " * self._style.base_indent)
        buf.append(k)
        buf.append(" " * self._style.mapping_whitespace_before_colon)
        buf.append(":")
        if isinstance(self.value, BlockItem) and getattr(
            self.value, "_multiline", True
        ) and next(self.value.children(), None) is not None:
            buf.append("\n")
        elif self._style.mapping_flow_on_next_line:
            buf.append("\n")
            buf.append(" " * self._style.base_indent)
            buf.append(" " * self._style.mapping_next_line_indent)
        else:
            buf.append(" " * self._style.mapping_flow_space_after_colon)
        buf.append(v)
        if not buf[-1].endswith("\n"):
            buf.append("\n")
        return "".join(buf)


def item(node: Any, stream: Optional[YamlStream] = None) -> Item:
    t = node
    if isinstance(t, Item):
        return t
    elif isinstance(t, Node):
        assert stream is not None
        if t.type == "flow_node" and t.children[0].type == "flow_sequence":
            return Sequence.from_yaml(t, stream)
        elif t.type == "block_node" and t.children[0].type == "block_sequence":
            return Sequence.from_yaml(t, stream)
        elif t.type == "flow_node" and t.children[0].type == "flow_mapping":
            return Mapping.from_yaml(t, stream)
        elif t.type == "block_node" and t.children[0].type == "block_mapping":
            return Mapping.from_yaml(t, stream)
        elif (
            t.type == "flow_node"
            and t.children[0].type == "plain_scalar"
            and t.children[0].children[0].type == "string_scalar"
        ):
            return String.from_yaml(t, stream, QuoteStyle.PLAIN)
        elif t.type == "flow_node" and t.children[0].type == "single_quote_scalar":
            return String.from_yaml(t, stream, QuoteStyle.SINGLE)
        elif t.type == "flow_node" and t.children[0].type == "double_quote_scalar":
            return String.from_yaml(t, stream, QuoteStyle.DOUBLE)
        elif t.type == "block_node" and t.children[0].type == "block_scalar":
            return String.from_yaml(t, stream, QuoteStyle.BLOCK)
        elif (
            t.type == "flow_node"
            and t.children[0].type == "plain_scalar"
            and t.children[0].children[0].type == "boolean_scalar"
        ):
            return Boolean.from_yaml(t, stream)
        elif (
            t.type == "flow_node"
            and t.children[0].type == "plain_scalar"
            and t.children[0].children[0].type == "integer_scalar"
        ):
            return Integer.from_yaml(t, stream)
        elif (
            t.type == "flow_node"
            and t.children[0].type == "plain_scalar"
            and t.children[0].children[0].type == "float_scalar"
        ):
            return Float.from_yaml(t, stream)
        elif (
            t.type == "flow_node"
            and t.children[0].type == "plain_scalar"
            and t.children[0].children[0].type == "null_scalar"
        ):
            return Null.from_yaml(t, stream)
        raise NotImplementedError(t)
    else:
        if t == None:  # noqa: E711
            return Null()
        elif isinstance(t, bool):
            return Boolean(t)
        elif isinstance(t, int):
            return Integer(t)
        elif isinstance(t, float):
            return Float(t)
        elif isinstance(t, str):
            return String(t, QuoteStyle.DOUBLE_PREFERRED)
        elif isinstance(t, dict):
            return Mapping(t, original=None, stream=None, annealed=True, multiline=True)
        elif isinstance(t, (list, tuple)):
            return Sequence(
                list(t),
                original=None,
                stream=None,
                annealed=True,
                multiline=True,
            )
        else:
            raise NotImplementedError(type(t))
