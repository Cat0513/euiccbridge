import unittest

from euiccbridge.core.gsm_pdu import (
    GSM7_TABLE,
    build_submit_pdus,
    decode_deliver_pdu,
    decode_number,
    decode_scts,
    encode_number,
    pack_7bit_septets,
    split_text_for_segments,
    unpack_7bit_septets,
)


def _build_fake_deliver_pdu(number: str, text: str, concat=None) -> str:
    """Construct a synthetic SMS-DELIVER PDU for round-trip decode testing."""
    number_hex, toa, digit_count = encode_number(number)
    udhi_bit = 0x40 if concat else 0x00
    first_octet = 0x04 | udhi_bit  # SMS-DELIVER
    parts = [f"{first_octet:02X}", f"{digit_count:02X}", f"{toa:02X}", number_hex, "00", "08"]
    # A fixed, plausible SCTS: 2024-07-11 10:30:00 +08:00
    scts = bytes([0x42, 0x70, 0x11, 0x01, 0x03, 0x00, 0x23])
    parts.append(scts.hex().upper())

    ud = bytearray()
    if concat:
        ref, total, seq = concat
        ud += bytes([0x05, 0x00, 0x03, ref, total, seq])
    ud += text.encode("utf-16-be")
    parts.append(f"{len(ud):02X}")
    parts.append(ud.hex().upper())
    return "00" + "".join(parts)  # "00" = no SMSC info in this synthetic PDU


class Gsm7BitPackingTests(unittest.TestCase):
    def test_pack_unpack_round_trip(self):
        septets = [0x41, 0x42, 0x43, 0x20, 0x7A, 0x01, 0x7F]
        packed = pack_7bit_septets(septets)
        unpacked = unpack_7bit_septets(packed, len(septets))
        self.assertEqual(unpacked, septets)


class NumberEncodingTests(unittest.TestCase):
    def test_international_number_round_trip(self):
        hex_str, toa, digit_count = encode_number("+8613800138000")
        self.assertEqual(toa, 0x91)
        self.assertEqual(decode_number(hex_str, digit_count, toa), "+8613800138000")

    def test_national_number_round_trip(self):
        hex_str, toa, digit_count = encode_number("10086")
        self.assertEqual(toa, 0x81)
        self.assertEqual(decode_number(hex_str, digit_count, toa), "10086")

    def test_odd_length_number_padding(self):
        hex_str, toa, digit_count = encode_number("123")
        self.assertEqual(decode_number(hex_str, toa=toa, digit_count=digit_count), "123")


class SegmentSplittingTests(unittest.TestCase):
    def test_short_text_single_segment(self):
        self.assertEqual(split_text_for_segments("hello"), ["hello"])

    def test_long_text_splits_at_67_chars(self):
        text = "x" * 150
        segments = split_text_for_segments(text)
        self.assertEqual(len(segments), 3)
        self.assertEqual(len(segments[0]), 67)
        self.assertEqual(len(segments[1]), 67)
        self.assertEqual(len(segments[2]), 16)
        self.assertEqual("".join(segments), text)


class SubmitPduBuildTests(unittest.TestCase):
    def test_single_segment_ascii(self):
        pdus = build_submit_pdus("10086", "hi")
        self.assertEqual(len(pdus), 1)
        pdu_hex, tpdu_len = pdus[0]
        self.assertTrue(pdu_hex.startswith("01"))  # SMS-SUBMIT, no UDHI
        self.assertIn("08", pdu_hex)  # DCS UCS2 present somewhere
        self.assertEqual(tpdu_len, len(bytes.fromhex(pdu_hex)))

    def test_long_text_sets_udhi_and_multiple_segments(self):
        pdus = build_submit_pdus("10086", "x" * 150)
        self.assertEqual(len(pdus), 3)
        for pdu_hex, _ in pdus:
            first_octet = int(pdu_hex[0:2], 16)
            self.assertTrue(first_octet & 0x40, "UDHI bit should be set for concatenated SMS")

    def test_chinese_text_encodes_as_ucs2(self):
        pdus = build_submit_pdus("10086", "你好")
        pdu_hex, _ = pdus[0]
        self.assertIn("4F60597D", pdu_hex)  # UTF-16BE for 你好


class DeliverPduDecodeTests(unittest.TestCase):
    def test_decode_ascii_message(self):
        pdu = _build_fake_deliver_pdu("+8613800138000", "hello there")
        decoded = decode_deliver_pdu(pdu)
        self.assertEqual(decoded.number, "+8613800138000")
        self.assertEqual(decoded.text, "hello there")
        self.assertEqual(decoded.alphabet, "ucs2")
        self.assertIsNone(decoded.concat_ref)

    def test_decode_chinese_message(self):
        pdu = _build_fake_deliver_pdu("10086", "您好，测试短信")
        decoded = decode_deliver_pdu(pdu)
        self.assertEqual(decoded.number, "10086")
        self.assertEqual(decoded.text, "您好，测试短信")

    def test_decode_concatenated_message_part(self):
        pdu = _build_fake_deliver_pdu("10086", "part two", concat=(42, 2, 2))
        decoded = decode_deliver_pdu(pdu)
        self.assertEqual(decoded.text, "part two")
        self.assertEqual(decoded.concat_ref, 42)
        self.assertEqual(decoded.concat_total, 2)
        self.assertEqual(decoded.concat_seq, 2)

    def test_decode_timestamp_is_present(self):
        pdu = _build_fake_deliver_pdu("10086", "hi")
        decoded = decode_deliver_pdu(pdu)
        self.assertIsNotNone(decoded.timestamp)
        self.assertTrue(decoded.timestamp.startswith("2024-07-11T10:30:00"))

    def test_decode_gsm7_default_alphabet_message(self):
        text = "hello world"
        septets = [GSM7_TABLE.index(c) for c in text]
        packed = pack_7bit_septets(septets)

        number_hex, toa, digit_count = encode_number("10086")
        parts = [f"{0x04:02X}", f"{digit_count:02X}", f"{toa:02X}", number_hex, "00", "00"]
        parts.append(bytes([0x42, 0x70, 0x11, 0x01, 0x03, 0x00, 0x23]).hex().upper())
        parts.append(f"{len(text):02X}")
        parts.append(packed.hex().upper())
        pdu = "00" + "".join(parts)

        decoded = decode_deliver_pdu(pdu)
        self.assertEqual(decoded.alphabet, "7bit")
        self.assertEqual(decoded.text, text)


class ScTimestampTests(unittest.TestCase):
    def test_decode_scts_basic(self):
        # 2024-07-11 10:30:00, +08:00 -> octets are nibble-swapped BCD per digit
        octets = bytes([0x42, 0x70, 0x11, 0x01, 0x03, 0x00, 0x23])
        self.assertEqual(decode_scts(octets), "2024-07-11T10:30:00+08:00")


if __name__ == "__main__":
    unittest.main()
