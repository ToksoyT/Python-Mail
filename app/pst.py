"""Outlook kişisel klasör dosyası (.pst) okuyucu — saf Python, salt okunur ([MS-PST], [MS-OXRTFCP], [MS-OXRTFEX]).

Katmanlar:
- NDB: başlık, düğüm (NBT) ve blok (BBT) B-ağaçları, veri / XBLOCK / alt düğüm blokları, permute/cyclic kodlama
- LTP: yığın (HN), BTH, özellik bağlamı (PC), tablo bağlamı (TC)
- İleti: klasör ağacı, içerik tablosu, ileti özellikleri, alıcılar, ekler (gömülü iletiler dahil) -> MIME

Dosya yalnızca okunur ("rb"); Outlook açıkken bile güvenle okunabilir. 4K sayfalı OST biçimi desteklenmez.
"""
from __future__ import annotations

import base64
import re
import struct
from datetime import datetime, timedelta, timezone
from email import policy
from email.message import EmailMessage
from email.parser import HeaderParser
from email.utils import format_datetime, formataddr, getaddresses

# [MS-PST] 5.1 mpbbCrypt: mpbbR | mpbbS | mpbbI (I, R'nin tersidir; doğrulandı)
_CRYPT = base64.b64decode(
    "QTYTYqghbrv0FswEf2ToXR7yyyp0xV410pVHnpYtmohMfYQ/26wxtkhf9sTYOYvnIzs4jsjB3yWxIKVGYE6c+6rTVlFFfFUAB8krnYWbCaCP"
    "rbMPY6uJS9enFVpxZkK/JkprmPrqd1OycAUs/Vk6hn7OBuuCeFfHjUOvtBzUW83i6SdPwwhygM+w7/Uobb4wTTSS1Q48IjLl5PmfwtEKgRLh"
    "7pGDduOX5mGKF3mkt9yQelyMAqbKad5QGhGTuVKHWPztHTdJG2rgKTOZvWzZlPNAVG/wxnO41j5lGEQf3WcQ8QwZ7K4DoRR7qQv/+KPAogH3"
    "LrwkaHUN/rovtdDaPRRTD1azyHqc62VIFxYVnwLMVHyDAA0MC6JiqHbb2e3HxaTcrIV01tCnm66alnFmw2OZuN1zko6EfaVe0V2TsVdRUICJ"
    "UpRPTgprvI1/bkdGQUBEARHLAz/39OGpjzw6+fvwGTCCCS7JnaCGSe5vTW3ELYE0JYcbiKr8BqESOP1MQnJkEzckanV3Q//mtEs2XOTYNT1F"
    "uSzstzErKQdoow5pexieITm+KBpbePUjyiqwrz7+BIzn5ZgyldP2Suim6unz1S9wIPIfBWetVRDOzeMnO9q618Im1JEd0hwiM/j68Vrvz5C2"
    "i7W9wL8Ilx5s4mHgxsFZq7tY3l/fYHl+sopH8bTmC2pySIVOnuvi+JRT4LugAuhaCavb47rGfMMQ3TkFljD1N2CCjMkTSmsd8/uPJpfKkRcB"
    "xDItbjGV/9kj0QBeedxEOxooxWFXIJA9g7lDvmfSRkJ2wG1bfrIPFik8qQNUDdpd3/a3x2LNjQbTaVyG1hT3pWZ1rLHpRSFwDIefdKQiTG+/"
    "H1aqLrN4M1Cwo5K8zxkcp2PLHk0+SxubT+fw7q06tVkE6kBVJVHleok4aFJ7/Ceu1736B/TMjl/vNZyEKxXVdzRJthIKf3GI/Z0YQX2T2Fgs"
    "zv4kr964NsihgKaZmKgvDoFlc+TCoorU4RHQCIsq8u2aZD/BbPns")
assert len(_CRYPT) == 768
_R, _S, _I = _CRYPT[:256], _CRYPT[256:512], _CRYPT[512:]

NID_MESSAGE_STORE = 0x21
NID_ROOT_FOLDER = 0x122
NID_RECIPIENT_TABLE = 0x692
NID_ATTACHMENT_TABLE = 0x671
NID_TYPE_HIERARCHY = 0x0D
NID_TYPE_CONTENTS = 0x0E

# Özellik kimlikleri (PidTag…)
P_SUBJECT, P_IMPORTANCE, P_MSG_CLASS = 0x0037, 0x0017, 0x001A
P_SUBMIT_TIME, P_DELIVERY_TIME = 0x0039, 0x0E06
P_SENT_REPR_NAME, P_SENT_REPR_ADDRTYPE, P_SENT_REPR_EMAIL = 0x0042, 0x0064, 0x0065
P_SENDER_NAME, P_SENDER_ADDRTYPE, P_SENDER_EMAIL, P_SENDER_SMTP = 0x0C1A, 0x0C1E, 0x0C1F, 0x5D01
P_SENT_REPR_SMTP = 0x5D02
P_HEADERS, P_MSG_FLAGS, P_MSG_SIZE, P_HASATTACH = 0x007D, 0x0E07, 0x0E08, 0x0E1B
P_BODY, P_RTF, P_HTML, P_CODEPAGE = 0x1000, 0x1009, 0x1013, 0x3FDE
P_MESSAGE_ID, P_IN_REPLY_TO, P_REFERENCES = 0x1035, 0x1042, 0x1039
P_DISPLAY_NAME, P_CONTENT_COUNT, P_UNREAD_COUNT, P_SUBFOLDERS, P_CONTAINER_CLASS = 0x3001, 0x3602, 0x3603, 0x360A, 0x3613
P_ROW_ID = 0x67F2
P_IPM_SUBTREE = 0x35E0
P_RECIP_TYPE, P_ADDRTYPE, P_EMAIL, P_SMTP = 0x0C15, 0x3002, 0x3003, 0x39FE
P_ATT_DATA, P_ATT_FILENAME, P_ATT_METHOD, P_ATT_LONGNAME, P_ATT_MIME, P_ATT_CID = \
    0x3701, 0x3704, 0x3705, 0x3707, 0x370E, 0x3712
P_ATT_HIDDEN, P_ATT_FLAGS = 0x7FFE, 0x3714

# Klasör sınıfları: yalnızca posta klasörleri gösterilir (takvim, kişiler, görevler ayrı içerik türleridir)
MAIL_CLASSES = ("", "IPF.Note", "IPF.Imap")


class PSTError(Exception):
    pass


def _u16(b, o):
    return struct.unpack_from("<H", b, o)[0]


def _u32(b, o):
    return struct.unpack_from("<I", b, o)[0]


def _u64(b, o):
    return struct.unpack_from("<Q", b, o)[0]


def _cyclic(data: bytes, key: int) -> bytes:
    """[MS-PST] 5.2 CryptCyclic (çözme ile kodlama aynı işlemdir)."""
    w = (key ^ (key >> 16)) & 0xFFFF
    out = bytearray(len(data))
    for i, b in enumerate(data):
        b = (b + (w & 0xFF)) & 0xFF
        b = _R[b]
        b = (b + (w >> 8)) & 0xFF
        b = _S[b]
        b = (b - (w >> 8)) & 0xFF
        b = _I[b]
        b = (b - (w & 0xFF)) & 0xFF
        out[i] = b
        w = (w + 1) & 0xFFFF
    return bytes(out)


def filetime_to_utc(ft: int) -> datetime | None:
    if not ft or ft >= 0x7FFFFFFFFFFFFFFF:
        return None
    try:
        return datetime(1601, 1, 1, tzinfo=timezone.utc) + timedelta(microseconds=ft // 10)
    except OverflowError:
        return None


# ===================================================================== NDB
class PSTFile:
    def __init__(self, path):
        self.path = str(path)
        self.f = open(self.path, "rb")
        h = self.f.read(564)
        if len(h) < 512 or h[:4] != b"!BDN":
            self.close()
            raise PSTError("Bu bir Outlook veri dosyası (.pst) değil.")
        if h[8:10] == b"SO":
            self.close()
            raise PSTError("Bu bir çevrimdışı önbellek dosyası (.ost); yalnızca .pst dosyaları açılabilir.")
        ver = _u16(h, 10)
        if ver in (14, 15):
            self.unicode = False
            nbt_ib, bbt_ib, self.crypt = _u32(h, 188), _u32(h, 196), h[461]
        elif ver in (21, 23):
            self.unicode = True
            nbt_ib, bbt_ib, self.crypt = _u64(h, 224), _u64(h, 240), h[513]
        elif ver == 36:
            self.close()
            raise PSTError("4K sayfalı biçim (Outlook 2013+ OST) desteklenmiyor.")
        else:
            self.close()
            raise PSTError(f"Desteklenmeyen PST sürümü ({ver}).")
        if self.crypt not in (0, 1, 2):
            self.close()
            raise PSTError("Bilinmeyen şifreleme yöntemi (parola korumalı / bozuk dosya?).")
        self.ptr = 8 if self.unicode else 4
        self.nbt: dict[int, tuple[int, int, int]] = {}      # nid -> (bidData, bidSub, nidParent)
        self.bbt: dict[int, tuple[int, int]] = {}           # bid -> (ib, cb)
        self._walk(nbt_ib, True)
        self._walk(bbt_ib, False)

    def close(self):
        try:
            self.f.close()
        except Exception:  # noqa: BLE001
            pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def _read(self, ib: int, cb: int) -> bytes:
        self.f.seek(ib)
        data = self.f.read(cb)
        if len(data) != cb:
            raise PSTError("Dosya beklenenden kısa (kesik / bozuk PST).")
        return data

    def _walk(self, root_ib: int, nbt: bool):
        u = self.unicode
        stack, seen = [root_ib], set()
        while stack:
            ib = stack.pop()
            if ib in seen:
                continue
            seen.add(ib)
            p = self._read(ib, 512)
            if u:
                c_ent, cb_ent, level = p[488], p[490], p[491]
            else:
                c_ent, cb_ent, level = p[496], p[498], p[499]
            for k in range(c_ent):
                o = k * cb_ent
                if level > 0:
                    stack.append(_u64(p, o + 16) if u else _u32(p, o + 8))
                elif nbt:
                    if u:
                        self.nbt[_u32(p, o)] = (_u64(p, o + 8), _u64(p, o + 16), _u32(p, o + 24))
                    else:
                        self.nbt[_u32(p, o)] = (_u32(p, o + 4), _u32(p, o + 8), _u32(p, o + 12))
                else:
                    if u:
                        self.bbt[_u64(p, o) & ~1] = (_u64(p, o + 8), _u16(p, o + 16))
                    else:
                        self.bbt[_u32(p, o) & ~1] = (_u32(p, o + 4), _u16(p, o + 8))

    # ---- bloklar
    def read_block(self, bid: int) -> bytes:
        ent = self.bbt.get(bid & ~1)
        if ent is None:
            raise PSTError(f"Blok bulunamadı ({bid:#x}).")
        data = self._read(*ent)
        if not bid & 2 and self.crypt:                      # yalnızca dış (veri) blokları kodlanır
            data = data.translate(_I) if self.crypt == 1 else _cyclic(data, bid & 0xFFFFFFFF)
        return data

    def node_blocks(self, bid: int) -> list[bytes]:
        """Düğüm verisi: tek blok ya da XBLOCK / XXBLOCK ile bölünmüş bloklar (sırayla)."""
        if not bid:
            return []
        if not bid & 2:
            return [self.read_block(bid)]
        d = self.read_block(bid)
        if d[0] != 1:
            raise PSTError("Beklenmeyen iç blok türü.")
        level, n, ptr = d[1], _u16(d, 2), self.ptr
        out = []
        for k in range(n):
            child = _u64(d, 8 + k * 8) if ptr == 8 else _u32(d, 8 + k * 4)
            out += [self.read_block(child)] if level == 1 else self.node_blocks(child)
        return out

    def node_data(self, bid: int) -> bytes:
        return b"".join(self.node_blocks(bid))

    def subnodes(self, bid: int) -> dict[int, tuple[int, int]]:
        """Alt düğüm ağacı (SLBLOCK / SIBLOCK): nid -> (bidData, bidSub)."""
        out: dict = {}
        if not bid:
            return out
        stack = [bid]
        u = self.unicode
        while stack:
            d = self.read_block(stack.pop())
            if d[0] != 2:
                raise PSTError("Beklenmeyen alt düğüm bloğu.")
            level, n = d[1], _u16(d, 2)
            base = 8 if u else 4
            for k in range(n):
                if level == 0:
                    if u:
                        o = base + k * 24
                        out[_u32(d, o)] = (_u64(d, o + 8), _u64(d, o + 16))
                    else:
                        o = base + k * 12
                        out[_u32(d, o)] = (_u32(d, o + 4), _u32(d, o + 8))
                else:
                    stack.append(_u64(d, base + k * 16 + 8) if u else _u32(d, base + k * 8 + 4))
        return out

    # ---- düğümler
    def node(self, nid: int) -> "Node":
        ent = self.nbt.get(nid)
        if ent is None:
            raise PSTError(f"Düğüm bulunamadı ({nid:#x}).")
        return Node(self, ent[0], ent[1])


class Node:
    """Veri + alt düğümler (bir klasör, ileti, ek ya da tablo)."""

    def __init__(self, pst: PSTFile, bid_data: int, bid_sub: int):
        self.pst, self.bid_data, self.bid_sub = pst, bid_data, bid_sub
        self._sub = None

    @property
    def sub(self) -> dict:
        if self._sub is None:
            self._sub = self.pst.subnodes(self.bid_sub)
        return self._sub

    def child(self, nid: int) -> "Node | None":
        ent = self.sub.get(nid)
        return Node(self.pst, ent[0], ent[1]) if ent else None

    def pc(self) -> "PropertyContext":
        return PropertyContext(self)

    def tc(self) -> "TableContext":
        return TableContext(self)


# ===================================================================== LTP
class Heap:
    def __init__(self, node: Node, expect: int):
        self.node = node
        self.blocks = node.pst.node_blocks(node.bid_data)
        if not self.blocks or len(self.blocks[0]) < 12 or self.blocks[0][2] != 0xEC:
            raise PSTError("Geçersiz yığın (HN) imzası.")
        if self.blocks[0][3] != expect:
            raise PSTError("Beklenmeyen yığın türü.")
        self.root = _u32(self.blocks[0], 4)

    def get(self, hid: int) -> bytes:
        if not hid:
            return b""
        idx, bi = (hid >> 5) & 0x7FF, hid >> 16
        if bi >= len(self.blocks) or idx == 0:
            raise PSTError("Geçersiz yığın adresi.")
        b = self.blocks[bi]
        pm = _u16(b, 0)
        start, end = _u16(b, pm + 4 + 2 * (idx - 1)), _u16(b, pm + 4 + 2 * idx)
        return b[start:end]

    def hnid(self, hnid: int) -> bytes:
        """HID (yığında) ya da NID (alt düğümde) ile gösterilen değer."""
        if hnid & 0x1F == 0:
            return self.get(hnid)
        ent = self.node.sub.get(hnid)
        return self.node.pst.node_data(ent[0]) if ent else b""

    def bth(self, hid: int) -> list[tuple[bytes, bytes]]:
        h = self.get(hid)
        if len(h) < 8 or h[0] != 0xB5:
            raise PSTError("Geçersiz BTH başlığı.")
        cb_key, cb_ent, levels, root = h[1], h[2], h[3], _u32(h, 4)
        out = []
        if not root:
            return out
        stack = [(root, levels)]
        while stack:
            hid_, lvl = stack.pop()
            d = self.get(hid_)
            if lvl > 0:
                step = cb_key + 4
                for o in range(0, len(d) - step + 1, step):
                    stack.append((_u32(d, o + cb_key), lvl - 1))
            else:
                step = cb_key + cb_ent
                for o in range(0, len(d) - step + 1, step):
                    out.append((d[o:o + cb_key], d[o + cb_key:o + step]))
        return out


_FIXED = {0x0002: 2, 0x0003: 4, 0x0004: 4, 0x000A: 4, 0x000B: 1, 0x0005: 8, 0x0006: 8, 0x0007: 8, 0x0014: 8,
          0x0040: 8}


def _decode(ptype: int, data: bytes, codepage: str = "cp1252"):
    if ptype in (0x0002,):
        return struct.unpack_from("<h", data.ljust(2, b"\0"))[0]
    if ptype in (0x0003, 0x000A):
        return struct.unpack_from("<i", data.ljust(4, b"\0"))[0]
    if ptype == 0x000B:
        return bool(data[:1] != b"\0" and data[:1] != b"")
    if ptype == 0x0004:
        return struct.unpack_from("<f", data.ljust(4, b"\0"))[0]
    if ptype in (0x0005, 0x0007):
        return struct.unpack_from("<d", data.ljust(8, b"\0"))[0]
    if ptype in (0x0006, 0x0014):
        return struct.unpack_from("<q", data.ljust(8, b"\0"))[0]
    if ptype == 0x0040:
        return filetime_to_utc(struct.unpack_from("<Q", data.ljust(8, b"\0"))[0])
    if ptype == 0x001F:
        return data.decode("utf-16-le", "replace").rstrip("\0")
    if ptype == 0x001E:
        return data.decode(codepage, "replace").rstrip("\0")
    if ptype in (0x101F, 0x101E, 0x1102):
        if len(data) < 4:
            return []
        n = _u32(data, 0)
        offs = [_u32(data, 4 + 4 * k) for k in range(n)] + [len(data)]
        parts = [data[offs[k]:offs[k + 1]] for k in range(n)]
        if ptype == 0x1102:
            return parts
        return [_decode(ptype & 0xFFF, p, codepage) for p in parts]
    return data          # ikili, GUID, nesne vb.


class PropertyContext:
    def __init__(self, node: Node):
        self.heap = Heap(node, 0xBC)
        self.props: dict[int, tuple[int, bytes]] = {}
        for key, val in self.heap.bth(self.heap.root):
            self.props[_u16(key, 0)] = (_u16(val, 0), val[2:6])
        self.codepage = "cp1252"
        cp = self.get(P_CODEPAGE) or self.get(0x3FFD)
        if isinstance(cp, int) and cp > 0:
            self.codepage = _cp_name(cp)

    def __contains__(self, pid):
        return pid in self.props

    def raw(self, pid: int) -> bytes | None:
        ent = self.props.get(pid)
        if ent is None:
            return None
        ptype, v = ent
        if ptype in _FIXED and _FIXED[ptype] <= 4:
            return v[:_FIXED[ptype]]
        return self.heap.hnid(_u32(v, 0))

    def get(self, pid: int, default=None):
        ent = self.props.get(pid)
        if ent is None:
            return default
        try:
            data = self.raw(pid)
            return _decode(ent[0], data, getattr(self, "codepage", "cp1252"))
        except (PSTError, struct.error, LookupError):
            return default

    def type_of(self, pid: int) -> int | None:
        ent = self.props.get(pid)
        return ent[0] if ent else None


class TableContext:
    def __init__(self, node: Node):
        self.heap = h = Heap(node, 0x7C)
        info = h.get(h.root)
        if not info or info[0] != 0x7C:
            raise PSTError("Geçersiz tablo başlığı.")
        n_cols = info[1]
        self.ceb_off, self.row_size = _u16(info, 6), _u16(info, 8)
        self.row_index_hid, self.rows_hnid = _u32(info, 10), _u32(info, 14)
        self.cols = []
        for k in range(n_cols):
            o = 22 + k * 8
            tag = _u32(info, o)
            self.cols.append((tag >> 16, tag & 0xFFFF, _u16(info, o + 4), info[o + 6], info[o + 7]))
        self.count = len(h.bth(self.row_index_hid)) if self.row_index_hid else 0

    def _row_blocks(self) -> list[bytes]:
        if not self.rows_hnid or not self.count:
            return []
        if self.rows_hnid & 0x1F == 0:
            return [self.heap.get(self.rows_hnid)]
        ent = self.heap.node.sub.get(self.rows_hnid)
        return self.heap.node.pst.node_blocks(ent[0]) if ent else []

    def rows(self, wanted: set | None = None):
        """Her satır için {özellik kimliği: değer} (yalnızca dolu hücreler)."""
        rs, left = self.row_size, self.count
        if not rs:
            return
        for blk in self._row_blocks():
            for o in range(0, len(blk) - rs + 1, rs):
                if left <= 0:
                    return
                left -= 1
                row = blk[o:o + rs]
                ceb = row[self.ceb_off:]
                out = {}
                for pid, ptype, ib, cb, ibit in self.cols:
                    if wanted is not None and pid not in wanted:
                        continue
                    if ibit // 8 >= len(ceb) or not (ceb[ibit // 8] >> (7 - ibit % 8)) & 1:
                        continue
                    cell = row[ib:ib + cb]
                    try:
                        if ptype in _FIXED and _FIXED[ptype] <= cb:
                            out[pid] = _decode(ptype, cell)
                        else:
                            out[pid] = _decode(ptype, self.heap.hnid(_u32(cell, 0)))
                    except (PSTError, struct.error, LookupError):
                        continue
                yield out


def _cp_name(cp: int) -> str:
    names = {65001: "utf-8", 1200: "utf-16-le", 20127: "ascii", 28591: "latin-1", 28599: "iso8859-9",
             28592: "iso8859-2", 50220: "iso2022_jp", 51932: "euc_jp", 936: "gbk", 949: "cp949", 950: "big5"}
    name = names.get(cp, f"cp{cp}")
    try:
        "".encode(name)
        return name
    except LookupError:
        return "cp1252"


# ===================================================================== sıkıştırılmış RTF / HTML
_PREBUF = (b"{\\rtf1\\ansi\\mac\\deff0\\deftab720{\\fonttbl;}{\\f0\\fnil \\froman \\fswiss \\fmodern \\fscript "
           b"\\fdecor MS Sans SerifSymbolArialTimes New RomanCourier{\\colortbl\\red0\\green0\\blue0\r\n\\par "
           b"\\pard\\plain\\f0\\fs20\\b\\i\\u\\tab\\tx")
assert len(_PREBUF) == 207


def decompress_rtf(data: bytes) -> bytes:
    """[MS-OXRTFCP] LZFu."""
    if len(data) < 16:
        return b""
    comp_size, raw_size, magic = struct.unpack_from("<III", data, 0)
    if magic == 0x414C454D:                          # 'MELA': sıkıştırılmamış
        return data[16:16 + raw_size]
    if magic != 0x75465A4C:                          # 'LZFu'
        raise PSTError("Bilinmeyen RTF sıkıştırması.")
    dic = bytearray(4096)
    dic[:207] = _PREBUF
    w, i, end = 207, 16, min(len(data), comp_size + 4)
    out = bytearray()
    while i < end:
        flags = data[i]
        i += 1
        for bit in range(8):
            if i >= end:
                break
            if flags & (1 << bit):
                if i + 1 >= end:
                    i = end
                    break
                ref = (data[i] << 8) | data[i + 1]
                i += 2
                off, ln = ref >> 4, (ref & 0xF) + 2
                if off == w:
                    return bytes(out[:raw_size])
                for k in range(ln):
                    c = dic[(off + k) & 0xFFF]
                    out.append(c)
                    dic[w] = c
                    w = (w + 1) & 0xFFF
            else:
                c = data[i]
                i += 1
                out.append(c)
                dic[w] = c
                w = (w + 1) & 0xFFF
    return bytes(out[:raw_size])


_RTF_TOKEN = re.compile(rb"\\([a-zA-Z]+)(-?\d+)? ?|\\'([0-9a-fA-F]{2})|\\([^a-zA-Z])|([{}])|([^\\{}\r\n]+)|[\r\n]+")
_SKIP_DEST = {b"fonttbl", b"colortbl", b"stylesheet", b"info", b"pict", b"header", b"footer", b"listtable",
              b"listoverridetable", b"rsidtbl", b"generator", b"xmlnstbl", b"themedata", b"colorschememapping",
              b"latentstyles", b"datastore", b"filetbl", b"revtbl", b"object", b"fldinst", b"mmathPr"}


def rtf_to_html(rtf: bytes) -> str | None:
    """[MS-OXRTFEX] HTML'den kapsüllenmiş RTF'ten özgün HTML'i çıkarır; kapsüllenmemişse None."""
    if b"\\fromhtml" not in rtf[:4096]:
        return None
    m = re.search(rb"\\ansicpg(\d+)", rtf[:4096])
    cp = _cp_name(int(m.group(1))) if m else "cp1252"
    out: list[str] = []
    buf = bytearray()

    def flush():
        if buf:
            out.append(buf.decode(cp, "replace"))
            buf.clear()
    # durum: (atla, htmlrtf, htmltag içinde)
    stack = []
    skip, htmlrtf, tag = False, False, False
    uc, pending_skip = 1, 0
    first_in_group = False
    for mt in _RTF_TOKEN.finditer(rtf):
        word, param, hexb, sym, brace, text = mt.groups()
        if brace == b"{":
            stack.append((skip, htmlrtf, tag, uc))
            first_in_group = True
            continue
        if brace == b"}":
            if stack:
                skip, htmlrtf, tag, uc = stack.pop()
            first_in_group = False
            continue
        starting, first_in_group = first_in_group, False
        if pending_skip and (text or hexb):
            if text and len(text) > pending_skip:
                text = text[pending_skip:]
                pending_skip = 0
            else:
                pending_skip -= len(text) if text else 1
                continue
        if word is not None:
            if starting and word in _SKIP_DEST:
                skip = True
                continue
            if word == b"htmltag":
                tag, skip = True, False
                continue
            if word == b"mhtmltag":
                skip = True
                continue
            if word == b"htmlrtf":
                htmlrtf = param != b"0"
                continue
            if word == b"uc":
                uc = int(param or 1)
                continue
            if skip or (htmlrtf and not tag):
                continue
            if word == b"par" or word == b"line":
                buf.extend(b"\r\n")
            elif word == b"tab":
                buf.extend(b"\t")
            elif word == b"u" and param:
                flush()
                n = int(param)
                out.append(chr(n + 65536 if n < 0 else n))
                pending_skip = uc
            continue
        if sym is not None:
            if sym == b"*":
                if not tag:
                    skip = True if starting else skip
                continue
            if skip or (htmlrtf and not tag):
                continue
            if sym in (b"\\", b"{", b"}"):
                buf.extend(sym)
            elif sym == b"~":
                buf.extend(b"\xa0")
            continue
        if skip or (htmlrtf and not tag):
            continue
        if hexb is not None:
            buf.append(int(hexb, 16))
        elif text is not None:
            buf.extend(text)
    flush()
    html = "".join(out).strip()
    return html or None


# ===================================================================== ileti katmanı
def _clean_subject(s: str | None) -> str:
    s = s or ""
    if s[:1] == "\x01" and len(s) >= 2:              # Outlook önek uzunluğu işareti
        s = s[2:]
    return s


def _smtp(name, addrtype, email, smtp=None) -> str:
    if smtp and "@" in smtp:
        return smtp
    if email and (addrtype or "").upper() == "SMTP" and "@" in email:
        return email
    return ""


class PSTReader:
    """Üst düzey: klasör ağacı, içerik listesi ve iletinin MIME'a çevrilmesi."""

    def __init__(self, path):
        self.pst = PSTFile(path)

    def close(self):
        self.pst.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def store_name(self) -> str:
        try:
            return self.pst.node(NID_MESSAGE_STORE).pc().get(P_DISPLAY_NAME) or ""
        except PSTError:
            return ""

    def _ipm_root(self) -> int:
        try:
            eid = self.pst.node(NID_MESSAGE_STORE).pc().get(P_IPM_SUBTREE)
            if isinstance(eid, bytes) and len(eid) >= 24:
                nid = _u32(eid, 20)
                if nid in self.pst.nbt:
                    return nid
        except PSTError:
            pass
        return NID_ROOT_FOLDER

    def folders(self) -> list[dict]:
        """[{nid, parent, name, count, unread, cls}] üst klasör önce; kök = kişisel klasörlerin üstü."""
        out: list[dict] = []
        root = self._ipm_root()
        seen = set()

        def walk(nid, parent, depth):
            if nid in seen or depth > 40:
                return
            seen.add(nid)
            hier = (nid & ~0x1F) | NID_TYPE_HIERARCHY
            if hier not in self.pst.nbt:
                return
            try:
                rows = list(self.pst.node(hier).tc().rows({P_ROW_ID, P_DISPLAY_NAME, P_CONTENT_COUNT,
                                                           P_UNREAD_COUNT, P_CONTAINER_CLASS, P_SUBFOLDERS}))
            except PSTError:
                return
            for r in rows:
                child = r.get(P_ROW_ID)
                if not isinstance(child, int) or child not in self.pst.nbt:
                    continue
                child &= 0xFFFFFFFF
                name, cls = r.get(P_DISPLAY_NAME), r.get(P_CONTAINER_CLASS)
                if name is None or cls is None:
                    try:
                        pc = self.pst.node(child).pc()
                        name = name if name is not None else pc.get(P_DISPLAY_NAME, "")
                        cls = cls if cls is not None else pc.get(P_CONTAINER_CLASS, "")
                    except PSTError:
                        pass
                cls = cls or ""
                if not (cls in MAIL_CLASSES or cls.startswith("IPF.Note")):
                    continue
                out.append({"nid": child, "parent": parent, "name": name or "(adsız)",
                            "count": r.get(P_CONTENT_COUNT) or 0, "unread": r.get(P_UNREAD_COUNT) or 0,
                            "cls": cls})
                walk(child, child, depth + 1)
        walk(root, None, 0)
        return out

    def contents(self, folder_nid: int) -> list[dict]:
        """Klasördeki iletilerin özeti (içerik tablosundan; gövde okunmaz — hızlı)."""
        nid = (folder_nid & ~0x1F) | NID_TYPE_CONTENTS
        if nid not in self.pst.nbt:
            return []
        want = {P_ROW_ID, P_SUBJECT, P_SENT_REPR_NAME, P_SENDER_NAME, P_DELIVERY_TIME, P_SUBMIT_TIME,
                P_MSG_FLAGS, P_MSG_SIZE, P_IMPORTANCE, P_MSG_CLASS, P_HASATTACH, P_SENT_REPR_EMAIL,
                P_SENT_REPR_ADDRTYPE, P_SENT_REPR_SMTP, P_DISPLAY_NAME, 0x0E04}
        out = []
        for r in self.pst.node(nid).tc().rows(want):
            mid = r.get(P_ROW_ID)
            if not isinstance(mid, int):
                continue
            mid &= 0xFFFFFFFF
            if mid not in self.pst.nbt:
                continue
            flags = r.get(P_MSG_FLAGS) or 0
            name = r.get(P_SENT_REPR_NAME) or r.get(P_SENDER_NAME) or ""
            addr = _smtp(name, r.get(P_SENT_REPR_ADDRTYPE), r.get(P_SENT_REPR_EMAIL), r.get(P_SENT_REPR_SMTP))
            out.append({"nid": mid, "subject": _clean_subject(r.get(P_SUBJECT)),
                        "sender": formataddr((name, addr)) if addr else name,
                        "to": r.get(0x0E04) or "",
                        "date": r.get(P_DELIVERY_TIME) or r.get(P_SUBMIT_TIME),
                        "is_read": bool(flags & 0x1), "has_att": bool(r.get(P_HASATTACH) or flags & 0x10),
                        "size": r.get(P_MSG_SIZE) or 0, "importance": r.get(P_IMPORTANCE),
                        "cls": r.get(P_MSG_CLASS) or ""})
        return out

    # ---- tam ileti
    def message_mime(self, nid: int) -> bytes:
        ent = self.pst.nbt.get(nid)
        if ent is None:
            raise PSTError("İleti bulunamadı.")
        return self._to_mime(Node(self.pst, ent[0], ent[1])).as_bytes(policy=policy.SMTP)

    def _recipients(self, node: Node) -> dict[int, list[str]]:
        out: dict[int, list[str]] = {1: [], 2: [], 3: []}
        tnode = node.child(NID_RECIPIENT_TABLE)
        if tnode is None:
            return out
        try:
            for r in tnode.tc().rows({P_RECIP_TYPE, P_DISPLAY_NAME, P_ADDRTYPE, P_EMAIL, P_SMTP, 0x3A20}):
                name = r.get(P_DISPLAY_NAME) or r.get(0x3A20) or ""
                addr = _smtp(name, r.get(P_ADDRTYPE), r.get(P_EMAIL), r.get(P_SMTP))
                kind = (r.get(P_RECIP_TYPE) or 1) & 0xF
                if addr or name:
                    out.setdefault(kind, []).append(formataddr((name, addr)) if addr else _quote_name(name))
        except PSTError:
            pass
        return out

    def _attachments(self, node: Node, depth: int):
        tnode = node.child(NID_ATTACHMENT_TABLE)
        if tnode is None:
            return
        try:
            rows = list(tnode.tc().rows({P_ROW_ID}))
        except PSTError:
            return
        for r in rows:
            anid = r.get(P_ROW_ID)
            if not isinstance(anid, int):
                continue
            anode = node.child(anid & 0xFFFFFFFF)
            if anode is None:
                continue
            try:
                pc = anode.pc()
            except PSTError:
                continue
            method = pc.get(P_ATT_METHOD, 1)
            name = pc.get(P_ATT_LONGNAME) or pc.get(P_ATT_FILENAME) or pc.get(P_DISPLAY_NAME) or "ek"
            mime = pc.get(P_ATT_MIME) or ""
            cid = (pc.get(P_ATT_CID) or "").strip("<>")
            hidden = bool(pc.get(P_ATT_HIDDEN))
            if method == 5 and depth < 3:                       # gömülü ileti -> message/rfc822
                raw = pc.raw(P_ATT_DATA) or b""
                if len(raw) >= 4:
                    sub = anode.child(_u32(raw, 0))
                    if sub is not None:
                        try:
                            inner = self._to_mime(sub, depth + 1)
                            yield {"kind": "msg", "name": _eml_name(name, inner), "msg": inner}
                        except PSTError:
                            pass
                continue
            if pc.type_of(P_ATT_DATA) != 0x0102:
                continue                                        # OLE nesnesi / başvuru: atlanır
            data = pc.raw(P_ATT_DATA) or b""
            yield {"kind": "file", "name": name, "mime": mime, "cid": cid, "hidden": hidden, "data": data}

    def _to_mime(self, node: Node, depth: int = 0) -> EmailMessage:
        pc = node.pc()
        cp = pc.codepage
        headers = None
        th = pc.get(P_HEADERS)
        if th:
            try:
                headers = HeaderParser(policy=policy.default).parsestr(th)
            except Exception:  # noqa: BLE001
                headers = None
        msg = EmailMessage(policy=policy.SMTP)

        def hdr(name):
            if headers is None:
                return None
            try:
                v = headers.get(name)
                return str(v) if v else None
            except Exception:  # noqa: BLE001
                return None

        # Kimden
        name = pc.get(P_SENT_REPR_NAME) or pc.get(P_SENDER_NAME) or ""
        addr = _smtp(name, pc.get(P_SENT_REPR_ADDRTYPE), pc.get(P_SENT_REPR_EMAIL), pc.get(P_SENT_REPR_SMTP)) or \
            _smtp(name, pc.get(P_SENDER_ADDRTYPE), pc.get(P_SENDER_EMAIL), pc.get(P_SENDER_SMTP))
        frm = formataddr((name, addr)) if addr else (hdr("From") or _quote_name(name))
        _set(msg, "From", frm)
        rec = self._recipients(node)
        for kind, field in ((1, "To"), (2, "Cc"), (3, "Bcc")):
            vals = rec.get(kind) or []
            if not vals and kind != 3 and hdr(field):
                vals = [hdr(field)]
            if vals:
                _set(msg, field, ", ".join(vals))
        _set(msg, "Subject", _clean_subject(pc.get(P_SUBJECT)))
        when = pc.get(P_DELIVERY_TIME) or pc.get(P_SUBMIT_TIME)
        if isinstance(when, datetime):
            _set(msg, "Date", format_datetime(when))
        for pid, field in ((P_MESSAGE_ID, "Message-ID"), (P_IN_REPLY_TO, "In-Reply-To"), (P_REFERENCES, "References")):
            v = pc.get(pid) or hdr(field)
            if v:
                _set(msg, field, " ".join(str(v).split()))
        imp = pc.get(P_IMPORTANCE)
        if imp == 2:
            _set(msg, "Importance", "High")
        elif imp == 0:
            _set(msg, "Importance", "Low")

        # Gövde
        text = pc.get(P_BODY)
        html = None
        hraw = pc.raw(P_HTML) if P_HTML in pc else None
        if hraw:
            m = re.search(rb"charset=[\"']?([\w-]+)", hraw[:2048], re.I)
            enc = m.group(1).decode("ascii", "replace") if m else cp
            try:
                html = hraw.decode(enc, "replace")
            except LookupError:
                html = hraw.decode(cp, "replace")
        elif P_RTF in pc:
            try:
                html = rtf_to_html(decompress_rtf(pc.raw(P_RTF) or b""))
            except (PSTError, struct.error, ValueError):
                html = None
        if text is None and pc.type_of(P_BODY) is None and html is None:
            text = ""
        atts = list(self._attachments(node, depth))
        inline = [a for a in atts if a["kind"] == "file" and a["cid"] and html and a["cid"] in html]
        files = [a for a in atts if a not in inline]

        if html:
            msg.set_content(text or "", subtype="plain", charset="utf-8")
            msg.add_alternative(html, subtype="html", charset="utf-8")
            if inline:
                alt = msg.get_payload()[1]
                for a in inline:
                    maintype, subtype = _split_mime(a["mime"], a["name"])
                    alt.add_related(a["data"], maintype=maintype, subtype=subtype, cid=f"<{a['cid']}>",
                                    filename=a["name"])
        else:
            msg.set_content(text or "", subtype="plain", charset="utf-8")
        for a in files:
            if a["kind"] == "msg":
                msg.add_attachment(a["msg"], filename=a["name"])
            else:
                maintype, subtype = _split_mime(a["mime"], a["name"])
                msg.add_attachment(a["data"], maintype=maintype, subtype=subtype, filename=a["name"])
        return msg


def _quote_name(name: str) -> str:
    name = (name or "").replace('"', "'")
    return f'"{name}" <>' if name else ""


def _set(msg, field, value):
    """Başlığı güvenle ekler (bozuk değerler iletiyi düşürmesin)."""
    if not value:
        return
    value = " ".join(str(value).split())
    try:
        msg[field] = value
    except Exception:  # noqa: BLE001
        try:
            if field in ("From", "To", "Cc", "Bcc"):
                parts = [formataddr((n, a)) if a else n for n, a in getaddresses([value])]
                msg[field] = ", ".join(p for p in parts if p)
        except Exception:  # noqa: BLE001
            pass


def _split_mime(mime: str, name: str) -> tuple[str, str]:
    import mimetypes
    mime = (mime or "").strip().lower()
    if "/" not in mime:
        mime = mimetypes.guess_type(name or "")[0] or "application/octet-stream"
    a, _, b = mime.partition("/")
    return a or "application", (b or "octet-stream").split(";")[0].strip()


def _eml_name(name: str, inner: EmailMessage) -> str:
    base = name if name and name != "ek" else (str(inner.get("Subject") or "ileti"))
    base = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", base).strip(" .")[:120] or "ileti"
    if base.lower().endswith((".eml", ".msg")):
        base = base.rsplit(".", 1)[0]
    return base + ".eml"
