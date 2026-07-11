"""GSM 03.40 / 03.38 SMS PDU encode/decode.

Scope, deliberately narrowed for reliability over completeness:

- Outgoing (SMS-SUBMIT) is always encoded as UCS2. This covers ASCII and
  Chinese with one code path instead of a second, error-prone GSM 7-bit
  packer, at the cost of a shorter per-segment length (70 chars instead of
  160). Long messages are split into UDH-concatenated segments.
- Incoming (SMS-DELIVER) is decoded according to the sender's actual DCS:
  UCS2, 7-bit default alphabet, or raw 8-bit. The 7-bit path is best-effort
  (see GSM7_TABLE) since GSM 03.38's default alphabet is not identical to
  ASCII; UCS2/8-bit decoding is exact.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import List, Optional, Sequence, Tuple


UCS2_MAX_CHARS_SINGLE = 70
UCS2_MAX_CHARS_SEGMENT = 67  # 140 octets - 6 octet UDH concatenation header, /2

# GSM 03.38 default alphabet, index -> character. Best-effort: covers the
# common Latin range exactly; used for decoding only, never for encoding.
GSM7_TABLE = [
    "@", "£", "$", "¥", "è", "é", "ù", "ì", "ò", "Ç", "\n", "Ø", "ø", "\r", "Å", "å",
    "Δ", "_", "Φ", "Γ", "Λ", "Ω", "Π", "Ψ", "Σ", "Θ", "Ξ", "\x1b", "Æ", "æ", "ß", "É",
    " ", "!", "\"", "#", "¤", "%", "&", "'", "(", ")", "*", "+", ",", "-", ".", "/",
    "0", "1", "2", "3", "4", "5", "6", "7", "8", "9", ":", ";", "<", "=", ">", "?",
    "¡", "A", "B", "C", "D", "E", "F", "G", "H", "I", "J", "K", "L", "M", "N", "O",
    "P", "Q", "R", "S", "T", "U", "V", "W", "X", "Y", "Z", "Ä", "Ö", "Ñ", "Ü", "§",
    "¿", "a", "b", "c", "d", "e", "f", "g", "h", "i", "j", "k", "l", "m", "n", "o",
    "p", "q", "r", "s", "t", "u", "v", "w", "x", "y", "z", "ä", "ö", "ñ", "ü", "à",
]


def unpack_7bit_septets(data: bytes, septet_count: int, bit_offset: int = 0) -> List[int]:
    """Unpack `septet_count` 7-bit values from `data`, starting at `bit_offset`."""
    bits: List[int] = []
    for byte in data:
        for i in range(8):
            bits.append((byte >> i) & 1)
    septets = []
    for i in range(septet_count):
        val = 0
        for b in range(7):
            idx = bit_offset + i * 7 + b
            if idx < len(bits):
                val |= bits[idx] << b
        septets.append(val & 0x7F)
    return septets


def pack_7bit_septets(septets: Sequence[int]) -> bytes:
    """Inverse of unpack_7bit_septets, no bit offset (used for round-trip tests)."""
    bits: List[int] = []
    for septet in septets:
        for b in range(7):
            bits.append((septet >> b) & 1)
    while len(bits) % 8 != 0:
        bits.append(0)
    out = bytearray()
    for i in range(0, len(bits), 8):
        byte = 0
        for b in range(8):
            byte |= bits[i + b] << b
        out.append(byte)
    return bytes(out)


def decode_gsm7(data: bytes, septet_count: int, bit_offset: int = 0) -> str:
    septets = unpack_7bit_septets(data, septet_count, bit_offset)
    chars = []
    i = 0
    while i < len(septets):
        value = septets[i]
        if value == 0x1B and i + 1 < len(septets):
            # Extension table: fall back to '?' for the handful of escaped
            # characters we don't map, rather than mis-rendering silently.
            chars.append("?")
            i += 2
            continue
        chars.append(GSM7_TABLE[value] if value < len(GSM7_TABLE) else "?")
        i += 1
    return "".join(chars)


def encode_number(number: str) -> Tuple[str, int, int]:
    """Return (semi_octet_hex, type_of_address, digit_count)."""
    is_international = number.startswith("+")
    digits = number[1:] if is_international else number
    toa = 0x91 if is_international else 0x81
    padded = digits if len(digits) % 2 == 0 else digits + "F"
    swapped = "".join(padded[i + 1] + padded[i] for i in range(0, len(padded), 2))
    return swapped.upper(), toa, len(digits)


def decode_number(hex_str: str, digit_count: int, toa: int) -> str:
    digits = ""
    for i in range(0, len(hex_str), 2):
        pair = hex_str[i : i + 2]
        if len(pair) < 2:
            break
        digits += pair[1] + pair[0]
    digits = digits[:digit_count]
    digits = "".join(c for c in digits if c.isdigit())
    ton = (toa >> 4) & 0x07
    return ("+" if ton == 1 else "") + digits


def decode_scts(octets: bytes) -> str:
    """Best-effort SCTS decode. Timezone sign handling is approximate."""

    def swap(b: int) -> int:
        return (b & 0x0F) * 10 + ((b >> 4) & 0x0F)

    yy, mm, dd, hh, mi, ss = (swap(b) for b in octets[:6])
    tz_raw = octets[6]
    sign = "-" if (tz_raw & 0x08) else "+"
    tz_quarters = swap(tz_raw & 0xF7)
    return f"20{yy:02d}-{mm:02d}-{dd:02d}T{hh:02d}:{mi:02d}:{ss:02d}{sign}{tz_quarters // 4:02d}:{(tz_quarters % 4) * 15:02d}"


def _dcs_alphabet(dcs: int) -> str:
    if dcs & 0xC0 == 0x00:
        bits = (dcs >> 2) & 0x03
        return {0: "7bit", 1: "8bit", 2: "ucs2"}.get(bits, "7bit")
    if dcs & 0xF0 in (0xC0, 0xD0):
        return "7bit"
    if dcs & 0xF0 == 0xE0:
        return "ucs2"
    return "7bit"


def split_text_for_segments(text: str) -> List[str]:
    if len(text) <= UCS2_MAX_CHARS_SINGLE:
        return [text]
    segments = []
    for i in range(0, len(text), UCS2_MAX_CHARS_SEGMENT):
        segments.append(text[i : i + UCS2_MAX_CHARS_SEGMENT])
    return segments


def build_submit_pdus(number: str, text: str, ref: Optional[int] = None) -> List[Tuple[str, int]]:
    """Build one or more SMS-SUBMIT PDUs (UCS2) for `text` to `number`.

    Returns a list of (pdu_hex_without_smsc_octet_count, tpdu_octet_length)
    pairs. The caller writes "00" (use default SMSC) + pdu_hex to the modem
    and issues AT+CMGS=<tpdu_octet_length>.
    """
    number_hex, toa, digit_count = encode_number(number)
    segments = split_text_for_segments(text)
    concatenated = len(segments) > 1
    if ref is None:
        ref = os.urandom(1)[0]

    pdus = []
    for seq, segment in enumerate(segments, start=1):
        udhi_bit = 0x40 if concatenated else 0x00
        first_octet = 0x01 | udhi_bit  # SMS-SUBMIT, no validity period
        parts = [f"{first_octet:02X}"]
        parts.append("00")  # TP-MR, let the modem assign
        parts.append(f"{digit_count:02X}")
        parts.append(f"{toa:02X}")
        parts.append(number_hex)
        parts.append("00")  # TP-PID
        parts.append("08")  # TP-DCS: UCS2

        ud_bytes = bytearray()
        if concatenated:
            ud_bytes += bytes([0x05, 0x00, 0x03, ref, len(segments), seq])
        ud_bytes += segment.encode("utf-16-be")

        parts.append(f"{len(ud_bytes):02X}")  # TP-UDL in octets (UCS2/8-bit)
        parts.append(ud_bytes.hex().upper())

        tpdu_hex = "".join(parts)
        pdus.append((tpdu_hex, len(bytes.fromhex(tpdu_hex))))
    return pdus


@dataclass
class DecodedPdu:
    number: str
    text: str
    timestamp: Optional[str]
    alphabet: str
    concat_ref: Optional[int] = None
    concat_total: Optional[int] = None
    concat_seq: Optional[int] = None


def decode_deliver_pdu(pdu_hex: str) -> DecodedPdu:
    """Decode an SMS-DELIVER PDU as returned by AT+CMGL in PDU mode."""
    data = bytes.fromhex(pdu_hex)
    offset = 0

    smsc_len = data[offset]
    offset += 1 + smsc_len

    first_octet = data[offset]
    offset += 1
    udhi = bool(first_octet & 0x40)

    oa_digit_count = data[offset]
    offset += 1
    oa_octets = (oa_digit_count + 1) // 2
    toa = data[offset]
    offset += 1
    oa_hex = data[offset : offset + oa_octets].hex().upper()
    offset += oa_octets
    number = decode_number(oa_hex, oa_digit_count, toa)

    pid = data[offset]
    offset += 1
    dcs = data[offset]
    offset += 1
    alphabet = _dcs_alphabet(dcs)

    scts_octets = data[offset : offset + 7]
    offset += 7
    timestamp = decode_scts(scts_octets) if len(scts_octets) == 7 else None

    udl = data[offset]
    offset += 1
    ud = data[offset:]

    concat_ref = concat_total = concat_seq = None
    if udhi and len(ud) > 0:
        udhl = ud[0]
        udh = ud[1 : 1 + udhl]
        rest_start_octets = 1 + udhl
        i = 0
        while i + 1 < len(udh):
            iei = udh[i]
            iei_len = udh[i + 1]
            iei_data = udh[i + 2 : i + 2 + iei_len]
            if iei == 0x00 and iei_len == 3:
                concat_ref, concat_total, concat_seq = iei_data[0], iei_data[1], iei_data[2]
            i += 2 + iei_len

        if alphabet == "ucs2":
            text = ud[rest_start_octets:].decode("utf-16-be", errors="replace")
        elif alphabet == "8bit":
            text = ud[rest_start_octets:].decode("latin-1", errors="replace")
        else:
            fill_bits_septets = -(-(rest_start_octets * 8) // 7)
            remaining_septets = max(udl - fill_bits_septets, 0)
            text = decode_gsm7(ud, remaining_septets, bit_offset=fill_bits_septets * 7)
    else:
        if alphabet == "ucs2":
            text = ud.decode("utf-16-be", errors="replace")
        elif alphabet == "8bit":
            text = ud.decode("latin-1", errors="replace")
        else:
            text = decode_gsm7(ud, udl)

    return DecodedPdu(
        number=number,
        text=text,
        timestamp=timestamp,
        alphabet=alphabet,
        concat_ref=concat_ref,
        concat_total=concat_total,
        concat_seq=concat_seq,
    )
