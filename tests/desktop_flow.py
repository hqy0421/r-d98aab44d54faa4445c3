"""Live Tk flow, exercised under an actual or virtual X display."""

from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import tkinter as tk
import unittest
from unittest.mock import patch

from framecadence.desktop import Workbench
from framecadence.exchange import load_project, read_reference
from framecadence.pixels import HEIGHT, WIDTH, develop_field, raster, render
from framecadence.session import Session

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def descendants(widget):
    for child in widget.winfo_children():
        yield child
        yield from descendants(child)


def invoke_button(root, text):
    button = next(widget for widget in descendants(root)
                  if widget.winfo_class() == "TButton" and widget.cget("text") == text)
    button.invoke()
    root.update()


def photo_bytes(photo):
    return bytes().join(bytes(photo.get(x, y))
                        for y in range(HEIGHT) for x in range(WIDTH))


class DesktopFlow(unittest.TestCase):
    def test_edit_roll_reopen_and_export_via_workbench(self):
        root = tk.Tk()
        self.addCleanup(root.destroy)
        bench = Workbench(root, Session(load_project(EXAMPLES / "station.json")))
        root.update()

        def invoke(text):
            button = next(widget for widget in descendants(root)
                          if widget.winfo_class() == "TButton" and widget.cget("text") == text)
            button.invoke()
            root.update()

        self.assertTrue(bench.program_image.winfo_viewable())
        self.assertTrue(bench.source_image.winfo_viewable())
        self.assertEqual(bench.images["program"].width(), 192)
        notebook = next(widget for widget in descendants(root) if widget.winfo_class() == "TNotebook")
        notebook.select(1)
        root.update()
        bench.reel_form["first"].set("bottom")
        invoke("Apply reel")
        self.assertEqual(bench.session.project.reel("A").first, "bottom")

        notebook.select(0)
        root.update()
        bench.roll_delta.set("2")
        invoke("Roll")
        self.assertEqual(int(bench.cuts.item("crossing", "values")[2]), 22)
        self.assertEqual(bench.go_to.get(), "22")
        bench.shot_form["speed"].set("3/2")
        invoke("Apply shot")
        self.assertEqual(str(bench.session.project.shot("crossing").speed), "3/2")

        bench.go_to.set("2")
        invoke("Go")
        rows = [bench.fields.item(item, "values") for item in bench.fields.get_children()]
        self.assertEqual([(row[0], int(row[2])) for row in rows], [("bottom", 1), ("top", 2)])
        shown_color = tuple(bench.images["program"].get(45, 42))
        invoke("Next")
        self.assertEqual(bench.go_to.get(), "2")
        self.assertEqual(bench.session.source_frame, 2)

        with TemporaryDirectory() as tmp:
            project = Path(tmp) / "saved.json"
            package = Path(tmp) / "frame.zip"
            with patch("framecadence.desktop.filedialog.asksaveasfilename", return_value=str(project)):
                invoke("Save project…")
            with patch("framecadence.desktop.filedialog.asksaveasfilename", return_value=str(package)):
                invoke("Export frame…")
            record, image = read_reference(package)
            self.assertEqual(record["program_frame"], 2)
            stride = int(192 * 3)
            offset = len(b"P6\n192 108\n255\n") + 42 * stride + 45 * 3
            self.assertEqual(tuple(image[offset:offset + 3]), shown_color)
            with patch("framecadence.desktop.filedialog.askopenfilename", return_value=str(project)):
                invoke("Open project…")
            with patch("framecadence.desktop.filedialog.askopenfilename", return_value=str(package)):
                invoke("Inspect reference…")
            self.assertEqual(bench.session.timeline.cuts, (22, 38, 54))
            self.assertEqual(bench.go_to.get(), "0")
            self.assertEqual(bench.status.get(), "Reference digest verified.")
            self.assertTrue(any(window.winfo_viewable() for window in root.winfo_children()
                                if isinstance(window, tk.Toplevel)))

    def test_single_field_development_marks_rows_and_keeps_cursor_and_assembly(self):
        root = tk.Tk()
        self.addCleanup(root.destroy)
        bench = Workbench(root, Session(load_project(EXAMPLES / "station.json")))
        root.update()
        bench.go_to.set("2")
        invoke_button(root, "Go")
        sample = bench.session.sample
        reel = bench.session.project.reel(sample.reel_id)
        stride = WIDTH * 3

        assembled = render(bench.session.project, sample)
        expected_top, top_rows = develop_field(reel, sample.fields, "top")

        # Switch to the top field alone: cursor stays at frame 2.
        bench.field_view.set("top")
        bench.refresh()
        root.update()
        self.assertEqual(bench.session.cursor, 2)
        self.assertEqual(bench.go_to.get(), "2")
        shown = bench.images["program"]
        self.assertEqual(shown.width(), WIDTH)
        self.assertEqual(photo_bytes(shown), expected_top)
        self.assertEqual(len(bench.row_ownership), HEIGHT)
        self.assertTrue(bench.row_ownership[0].scanned)
        self.assertFalse(bench.row_ownership[1].scanned)
        # The gutter carries one mark per raster row, coloured by ownership.
        marks = [item for item in bench.program_canvas.find_all()
                 if "mark" in bench.program_canvas.gettags(item)]
        self.assertEqual(len(marks), HEIGHT)
        # The evidence tree highlights exactly the developed field.
        self.assertEqual(bench.fields.selection(), ("field-0",))

        # Click a real scan row and a filled row to read their provenance.
        bench.read_program_row(SimpleNamespace(x=40, y=0))
        self.assertIn("real top scan row", bench.row_readout.cget("text"))
        bench.read_program_row(SimpleNamespace(x=40, y=1))
        self.assertIn("filled", bench.row_readout.cget("text"))
        self.assertIn("0 and 2", bench.row_readout.cget("text"))

        # Back to both fields: same cursor, byte-identical original assembly.
        bench.field_view.set("both")
        bench.refresh()
        root.update()
        self.assertEqual(bench.session.cursor, 2)
        self.assertEqual(bench.row_ownership, ())
        restored = photo_bytes(bench.images["program"])
        self.assertEqual(restored, assembled)
        self.assertEqual(bench.fields.selection(), ())

    def test_progressive_frame_disables_field_choice_and_keeps_full_raster(self):
        root = tk.Tk()
        self.addCleanup(root.destroy)
        bench = Workbench(root, Session(load_project(EXAMPLES / "station.json")))
        root.update()
        # Frame 20 is the first frame of the progressive reel B shot.
        bench.seek(20)
        root.update()
        self.assertFalse(bench.session.sample.fields)
        self.assertEqual(bench.field_view.get(), "both")
        for button in bench.field_buttons.values():
            self.assertIn("disabled", button.state())
        self.assertEqual(bench.row_ownership, ())
