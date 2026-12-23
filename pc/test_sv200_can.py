import struct
import unittest
import zlib
from functools import reduce
from operator import xor
from sv200_can import SV200, SYNC


def sentence(s):
    return f"${s}*{reduce(xor,s.encode()):02X}\r\n".encode()


def binary():
    payload = bytearray(270)
    struct.pack_into("<Hddd", payload, 0, 2300, 455.25, 30., 120.)
    struct.pack_into("<3f", payload, 46, -2., 1., 67.)
    struct.pack_into("<HfHH", payload, 130, 66, 0.5, 22, 20)
    struct.pack_into("<6f", payload, 150, 1., 2., 3., 4., 5., 6.)
    raw = SYNC + struct.pack("<HHHI", len(payload), 42, 2300, 455250) + bytes(8) + payload
    return raw + struct.pack("<I", zlib.crc32(raw))


class TestStream(unittest.TestCase):
    def feed(self, stream, width=8):
        parser = SV200()
        out = []
        for i in range(0, len(stream), width):
            self.assertEqual(parser.feed(0x124,b"noise",1), [])
            out.extend(parser.feed(0x123,stream[i:i+width],1))
        return parser, out

    def test_mixed(self):
        s = (b"junk$GNGSA,M,3,05,13,02,29,20,15,30,07,,,,,1.1,0.6,0.9*23\r\n"
             + binary() + sentence("GNRMC,102030,A,3120.0,S,12130.0,W,1,90,010126,,,A")
             + sentence("OPTIINSPVAXA,66,2332,461425.300,30,120,0,1,2,3,4,5,6,12,13,1.5"))
        for width in range(1,9):
            _, out = self.feed(s,width)
            self.assertEqual([d["type"] for d in out],["GSA","INSPVATZCB","RMC","INSPVAXA"])
            self.assertEqual(out[0]["hdop"],0.6)
            self.assertEqual(out[1]["gyro_z"],3.)
            self.assertEqual(out[1]["gnss_mode"],4)
            self.assertEqual(out[1]["gnss_mode_text"],"RTK固定解")
            self.assertEqual(out[1]["ins_mode_text"],"组合导航")
            self.assertTrue(out[1]["has_nav"])
            self.assertEqual(out[1]["ns2"],20)
            self.assertEqual(out[2]["lon"],-121.5)
            self.assertEqual(out[2]["status_text"],"有效")
            self.assertEqual(out[3]["yaw"],6.)
            self.assertEqual(out[3]["ins_mode_text"],"组合导航")
            self.assertEqual(out[3]["gnss_mode_text"],"RTK固定解")
            self.assertTrue(out[3]["has_nav"])

    def test_missing(self):
        a = sentence("GNGGA,102030,3120.0,N,12130.0,E,4,10,1,22,M,2,M,,")
        b = sentence("GNGGA,102031,,,,,0,00,,,,,,,")
        p, out = self.feed(a+b)
        self.assertEqual(out[0]["quality_text"],"RTK固定解")
        self.assertIsNone(out[1]["lat"])
        self.assertEqual(out[1]["quality"],0)
        self.assertEqual(out[1]["quality_text"],"无定位")
        self.assertTrue(p.snapshot(5)["GNGGA"]["stale"])
        self.assertFalse(p.feed(0x123,a[:5],10))
        self.assertFalse(p.feed(0x123,a[5:],12))
        self.assertEqual(p.stats["gap_reset"],1)

    def test_pages(self):
        a = sentence("GPGSV,2,1,05,01,10,100,,02,20,130,44,03,21,125,40,04,10,112,39,1")
        b = sentence("GPGSV,2,2,05,07,30,112,41,1")
        _, out = self.feed(b+a+b)
        self.assertFalse(out[0]["complete"])
        self.assertEqual(len(out[2]["all_satellites"]),5)
        self.assertIsNone(out[2]["all_satellites"][0]["snr"])

    def test_recovery(self):
        a = sentence("GNRMC,102030,V,,,,,,,,,,")
        bad = bytearray(binary())
        bad[80] ^= 1
        p, out = self.feed(a[:10]+b"$ABC*01"+bad+binary()[:55]+a)
        self.assertEqual([d["type"] for d in out],["RMC"])
        self.assertEqual(out[0]["status_text"],"无效")
        self.assertEqual(p.stats["bad_crc"],1)
        self.assertEqual(p.stats["bad_xor"],1)


if __name__=="__main__":
    unittest.main()
