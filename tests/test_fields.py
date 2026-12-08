import unittest
from pathlib import Path

from framecadence.exchange import load_project
from framecadence.mapping import Timeline
from framecadence.pixels import HEIGHT, WIDTH, develop_field, raster, render
from framecadence.session import Session

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
STRIDE = WIDTH * 3


def row(rgb, index):
    return rgb[index * STRIDE:(index + 1) * STRIDE]


def average(left, right):
    return bytes((left[index] + right[index]) // 2 for index in range(STRIDE))


def parity_index(parity):
    return 0 if parity == "top" else 1


class FieldDevelopmentTests(unittest.TestCase):
    def setUp(self):
        self.project = load_project(EXAMPLES / "station.json")
        self.session = Session(self.project)

    def test_developed_rows_split_into_real_scans_and_same_field_fills(self):
        sample = self.session.timeline.sample(2)
        reel = self.project.reel("A")
        top, top_rows = develop_field(reel, sample.fields, "top")
        bottom, bottom_rows = develop_field(reel, sample.fields, "bottom")
        self.assertEqual(len(top_rows), HEIGHT)
        self.assertTrue(all(item.row == index for index, item in enumerate(top_rows)))
        self.assertEqual([item.scanned for item in top_rows],
                         [index % 2 == 0 for index in range(HEIGHT)])
        self.assertEqual([item.scanned for item in bottom_rows],
                         [index % 2 == 1 for index in range(HEIGHT)])
        # A real scan row is byte-identical to that field's own film-frame raster.
        top_frame = raster(reel, sample.fields[0].frame)
        bottom_frame = raster(reel, sample.fields[1].frame)
        for index in range(0, HEIGHT, 2):
            self.assertEqual(row(top, index), row(top_frame, index))
            self.assertEqual(top_rows[index].sources, (index,))
        for index in range(1, HEIGHT, 2):
            self.assertEqual(row(bottom, index), row(bottom_frame, index))
            self.assertEqual(bottom_rows[index].sources, (index,))

    def test_fills_never_borrow_the_other_field_or_other_film_frame(self):
        sample = self.session.timeline.sample(2)
        reel = self.project.reel("A")
        developed, ownership = develop_field(reel, sample.fields, "top")
        selected = next(field for field in sample.fields if field.parity == "top")
        own_frame = raster(reel, selected.frame)
        for item in ownership:
            if item.scanned:
                continue
            # Every donor is a real scan row of the SAME parity/field, so the
            # opposite field's film frame can never contribute an edge colour.
            self.assertTrue(all(donor % 2 == parity_index(selected.parity)
                                for donor in item.sources))
            if len(item.sources) == 1:
                self.assertEqual(row(developed, item.row), row(own_frame, item.sources[0]))
            else:
                donors = [row(own_frame, donor) for donor in item.sources]
                self.assertEqual(row(developed, item.row), average(*donors))

    def test_interior_fills_average_neighbours_and_borders_replicate(self):
        sample = self.session.timeline.sample(2)
        reel = self.project.reel("A")
        own_frame = raster(reel, sample.fields[0].frame)
        developed, ownership = develop_field(reel, sample.fields, "top")
        # Row 1 is between real top rows 0 and 2; row 107 sits past the last top row 106.
        self.assertEqual(ownership[1].sources, (0, 2))
        self.assertEqual(row(developed, 1), average(row(own_frame, 0), row(own_frame, 2)))
        self.assertEqual(ownership[107].sources, (106,))
        self.assertEqual(row(developed, 107), row(own_frame, 106))
        bottom, bottom_rows = develop_field(reel, sample.fields, "bottom")
        self.assertEqual(bottom_rows[0].sources, (1,))
        self.assertEqual(row(bottom, 0), row(raster(reel, sample.fields[1].frame), 1))

    def test_two_field_render_is_unchanged_and_single_field_is_a_distinct_picture(self):
        sample = self.session.timeline.sample(2)
        reel = self.project.reel("A")
        assembled = render(self.project, sample)
        top, _ = develop_field(reel, sample.fields, "top")
        bottom, _ = develop_field(reel, sample.fields, "bottom")
        self.assertNotEqual(top, assembled)
        self.assertNotEqual(bottom, assembled)
        self.assertNotEqual(top, bottom)

    def test_synthetic_tail_field_marks_every_row_as_filled_from_itself(self):
        project = load_project(EXAMPLES / "gate-check.json")
        sample = Timeline(project).sample(0)
        reel = project.reel("X")
        developed, ownership = develop_field(reel, sample.fields, "top")
        self.assertTrue(all(not item.scanned and item.tail_fill for item in ownership))
        own = raster(reel, sample.fields[1].frame)
        # Even a synthetic tail rebuilds only from its own frame and its own
        # field parity (top -> even rows); borders replicate the edge row.
        self.assertEqual(row(developed, 0), row(own, 0))
        self.assertEqual(row(developed, 1), average(row(own, 0), row(own, 2)))
        self.assertEqual(ownership[0].sources, (0,))
        self.assertEqual(ownership[1].sources, (0, 2))
        self.assertEqual(ownership[107].sources, (106,))
        # The real bottom field still carries its scanned rows.
        bottom, bottom_rows = develop_field(reel, sample.fields, "bottom")
        self.assertTrue(all(item.scanned for item in bottom_rows if item.row % 2 == 1))
        self.assertEqual(row(bottom, 1), row(own, 1))

    def test_bottom_first_reel_still_develops_each_parity_on_its_own_rows(self):
        # Reel C scans bottom first; field development must key on parity, not order.
        frame = next(index for index in range(self.project.length)
                     if self.session.timeline.sample(index).reel_id == "C")
        sample = self.session.timeline.sample(frame)
        reel = self.project.reel(sample.reel_id)
        self.assertEqual(reel.first, "bottom")
        for parity, index in (("top", 0), ("bottom", 1)):
            developed, ownership = develop_field(reel, sample.fields, parity)
            expected_scan = [row % 2 == index for row in range(HEIGHT)]
            self.assertEqual([item.scanned for item in ownership], expected_scan)
            field = next(item for item in sample.fields if item.parity == parity)
            own = raster(reel, field.frame)
            for line in range(HEIGHT):
                if line % 2 == index:
                    self.assertEqual(row(developed, line), row(own, line))
                self.assertTrue(all(donor % 2 == index for donor in ownership[line].sources))

    def test_unknown_parity_is_rejected(self):
        sample = self.session.timeline.sample(2)
        with self.assertRaises(ValueError):
            develop_field(self.project.reel("A"), sample.fields, "middle")


if __name__ == "__main__":
    unittest.main()
