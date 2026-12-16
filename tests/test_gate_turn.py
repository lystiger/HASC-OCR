"""Gate-turn R1: a photo the gate says is turned is read a second time the right way up (Acceptance 1-4, Pretest fixes).

Made-up photos and replies through a fake transport; no request leaves the machine.
"""
import base64
from datetime import timedelta
import io

from PIL import Image

from hasc import intake
from hasc.reader.reader import TransportError
from hasc.worker.gate import DAILY_CAP
from tests.test_zalo_gate import GateTest, back, front, vn

GOOD = dict(day=19, month=10, shift=1)
BAD_DATE = dict(day=17, month=11, shift=1)  # outside the lookback: the guess from the send time is used
SIZE = (60, 40)
RED = (255, 0, 0)


def marked_photo():
    """A white landscape photo with a red block at its top-left corner."""
    image = Image.new("RGB", SIZE, "white")
    image.paste(RED, (0, 0, 20, 20))
    out = io.BytesIO()
    image.save(out, "JPEG", quality=95, subsampling=0)
    return out.getvalue()


def sent_image(body):
    url = body["messages"][0]["content"][1]["image_url"]["url"].split(",", 1)[1]
    return Image.open(io.BytesIO(base64.b64decode(url)))


def is_red(pixel):
    return pixel[0] > 200 and pixel[1] < 80 and pixel[2] < 80


class TurnedPhotoIsReadAgain(GateTest):
    def calls(self, inbox_id):
        return [tuple(r) for r in self.conn.execute(
            "SELECT id, ok FROM gate_calls WHERE inbox_id = ? ORDER BY id", (inbox_id,))]

    def test_a_bad_date_on_the_upside_down_read_is_filed_from_the_second_read(self):
        row = self.deliver(vn(2026, 10, 19, 15))
        counts = self.batch(front(turn="180", **BAD_DATE), front(turn="none", **GOOD))
        self.assertEqual(counts["new"], 1)
        self.assertEqual(len(self.calls(row)), 2)
        self.assertEqual(self.count("gate_calls"), 2)
        sheet = self.sheet(row)
        self.assertEqual((sheet["production_date"], sheet["shift"], sheet["page_no"]), ("2026-10-19", 1, 1))
        self.assertEqual(self.count("events", "action = 'zalo_unsure'"), 0)
        photo = self.conn.execute("SELECT turn FROM photos WHERE sheet_id = ?", (sheet["id"],)).fetchone()
        self.assertEqual(photo["turn"], 180, "the photo keeps the first reply's turn")

    def test_the_second_dispatch_has_its_own_row_and_trace_link(self):
        row = self.deliver(vn(2026, 10, 19, 15))
        self.batch(front(turn="180"), front())
        first, second = self.calls(row)
        self.assertLess(first[0], second[0])
        self.assertEqual(self.transport.bodies[0]["messages"][0]["content"][0]["text"],
                         self.transport.bodies[1]["messages"][0]["content"][0]["text"])
        self.assertEqual(self.transport.bodies[0]["model"], self.transport.bodies[1]["model"])

    def test_no_turn_or_turn_none_is_one_call(self):
        row = self.deliver(vn(2026, 10, 19, 15))
        other = self.deliver(vn(2026, 10, 19, 15, 5), sender="u-b")
        self.batch(front(turn="none"), front(turn=None, nets=("1", "2", "3")))
        self.assertEqual((len(self.calls(row)), len(self.calls(other))), (1, 1))
        self.assertEqual(len(self.transport.bodies), 2)

    def test_an_unknown_turn_word_is_one_call(self):
        row = self.deliver(vn(2026, 10, 19, 15))
        self.batch(front(turn="up"))
        self.assertEqual(len(self.calls(row)), 1)

    def test_a_malformed_second_reply_files_from_the_first(self):
        row = self.deliver(vn(2026, 10, 19, 15))
        self.batch(front(turn="180", **BAD_DATE), "no header here")
        self.assertEqual(self.calls(row)[1][1], 1)
        self.assert_unsure(self.inbox(row)["sheet_id"], intake.UNSURE_BAD_DATE, read="17/11 ca 1")

    def test_a_failed_second_call_files_from_the_first(self):
        row = self.deliver(vn(2026, 10, 19, 15))
        self.batch(front(turn="180", **BAD_DATE), TransportError("down"))
        self.assertEqual([ok for _, ok in self.calls(row)], [1, 0])
        self.assertEqual(self.inbox(row)["status"], "filed")
        self.assert_unsure(self.inbox(row)["sheet_id"], intake.UNSURE_BAD_DATE, read="17/11 ca 1")

    def test_a_cap_that_leaves_one_call_reads_once_and_the_next_photo_waits(self):
        at = vn(2026, 10, 19, 12)
        self.fill_calls(DAILY_CAP - 1, at)
        row = self.deliver(vn(2026, 10, 19, 15))
        later = self.deliver(vn(2026, 10, 19, 15, 5), sender="u-b")
        counts = self.batch(front(turn="180", **BAD_DATE))
        self.assertEqual(len(self.calls(row)), 1)
        self.assertEqual((counts["new"], counts["over_cap"]), (1, 1))
        self.assertEqual(self.inbox(later)["status"], "delivered")
        self.assert_unsure(self.inbox(row)["sheet_id"], intake.UNSURE_BAD_DATE, read="17/11 ca 1")
        self.assertEqual(self.count("gate_calls"), DAILY_CAP)

    def test_the_cap_is_counted_again_when_the_vietnam_day_changes_before_the_second_read(self):
        self.fill_calls(DAILY_CAP - 1, vn(2026, 10, 19, 12))
        row = self.deliver(vn(2026, 10, 19, 15))
        times = iter([vn(2026, 10, 19, 23, 59), vn(2026, 10, 20, 0, 1), vn(2026, 10, 20, 0, 1)])
        self.batch(front(turn="180", **BAD_DATE), front(**GOOD), clock=lambda: next(times))
        self.assertEqual(len(self.calls(row)), 2)
        self.assertEqual(self.count("events", "action = 'zalo_unsure'"), 0)

    def test_a_second_reply_that_is_also_turned_makes_no_third_call(self):
        for turn in ("180", "left", "right"):
            with self.subTest(second=turn):
                row = self.deliver(vn(2026, 10, 19, 15), sender=f"u-{turn}")
                before = len(self.transport.bodies)
                self.batch(front(turn="180", **BAD_DATE), front(turn=turn, **GOOD, nets=(turn, "2", "3")))
                self.assertEqual(len(self.transport.bodies) - before, 2)
                self.assertEqual(len(self.calls(row)), 2)

    def test_each_turn_sends_the_second_read_the_photo_turned_that_way(self):
        # PIL's rotate turns counter-clockwise: the top-left corner goes to the bottom-right (180), bottom-left (left)
        # or top-right (right); left and right swap the sides.
        expected = {"180": (SIZE, lambda im: (is_red(im.getpixel((SIZE[0] - 5, SIZE[1] - 5))), is_red(im.getpixel((5, 5))))),
                    "left": (SIZE[::-1], lambda im: (is_red(im.getpixel((5, SIZE[0] - 5))), is_red(im.getpixel((5, 5))))),
                    "right": (SIZE[::-1], lambda im: (is_red(im.getpixel((SIZE[1] - 5, 5))), is_red(im.getpixel((5, 5)))))}
        for turn, (size, corners) in expected.items():
            with self.subTest(turn=turn):
                row = self.deliver(vn(2026, 10, 19, 15), sender=f"u-{turn}", data=marked_photo())
                before = len(self.transport.bodies)
                self.batch(front(turn=turn), front(nets=(turn, "2", "3")))
                first, second = (sent_image(b) for b in self.transport.bodies[before:])
                self.assertEqual(first.size, SIZE)
                self.assertTrue(is_red(first.getpixel((5, 5))), "the first read sees the photo as stored")
                self.assertEqual(second.size, size)
                moved, old_corner = corners(second)
                self.assertTrue(moved, "the red corner moved where the turn puts it")
                self.assertFalse(old_corner)
                self.assertEqual(self.inbox(row)["status"], "filed")


class SecondReadFilesLikeAFirstRead(GateTest):
    def two_photos(self, second_nets):
        first = self.deliver(vn(2026, 10, 19, 15))
        again = self.deliver(vn(2026, 10, 19, 15, 5), sender="u-b")
        self.batch(front(**GOOD), front(turn="180", **BAD_DATE), front(**GOOD, nets=second_nets))
        return first, again

    def test_a_paper_already_at_the_corrected_key_with_the_same_fingerprint_is_a_resend(self):
        first, again = self.two_photos(("13.6", "14.2", "14.4"))
        item = self.inbox(again)
        self.assertEqual((item["outcome"], item["sheet_id"], item["page_no"]),
                         ("resend", self.inbox(first)["sheet_id"], 1))

    def test_a_paper_already_at_the_corrected_key_with_another_fingerprint_gets_the_next_page(self):
        first, again = self.two_photos(("9", "9", "9"))
        item = self.inbox(again)
        self.assertEqual((item["outcome"], item["page_no"]), ("new", 3))
        self.assertNotEqual(item["sheet_id"], self.inbox(first)["sheet_id"])

    def test_a_second_read_that_is_a_back_is_filed_as_a_back(self):
        front_row = self.deliver(vn(2026, 10, 19, 15))
        side = self.deliver(vn(2026, 10, 19, 15, 5), sender="u-b")
        counts = self.batch(front(**GOOD), back(turn="180"), back())
        self.assertEqual(counts["back"], 1)
        self.assertEqual(self.sheet(side)["layout"], "back")
        self.assertEqual(self.conn.execute("SELECT turn FROM photos WHERE sheet_id = ?",
                                           (self.inbox(side)["sheet_id"],)).fetchone()[0], 180)
        self.assertEqual(self.inbox(front_row)["status"], "filed")
