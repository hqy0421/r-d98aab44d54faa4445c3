"""Tk workbench for editing and inspecting a film conform."""

from dataclasses import replace
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from ..media.exchange import read_reference
from ..media.pixels import develop_field, ppm, raster, render
from ..conform.project import Shot, rational

INK = "#172129"
PAPER = "#edf0ed"
MUTED = "#47565b"
ACCENT = "#f4be74"
WHITE = "#ffffff"
SCAN_MARK = "#7bd88f"      # rows the selected field really scanned
FILL_MARK = "#e46b35"      # rows reconstructed from the same field
FIELD_VIEWS = (("both", "Both fields"), ("top", "Top field only"), ("bottom", "Bottom field only"))


class Workbench:
    def __init__(self, root, session):
        self.root = root
        self.session = session
        self.images = {}
        self.strip_cells = []
        self.selected_shot = None
        self.selected_reel = None
        self.root.title("FrameCadence")
        self.root.geometry("1080x790")
        self.root.minsize(970, 726)
        self.root.configure(bg=PAPER)

        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure("TFrame", background=PAPER)
        style.configure("TLabel", background=PAPER, foreground=INK, padding=(0, 1))
        style.configure("TButton", padding=(7, 4))
        style.configure("TNotebook", background=PAPER)
        style.configure("TLabelframe", background=PAPER, padding=7)
        style.configure("TLabelframe.Label", background=PAPER, foreground=INK)
        style.configure("Treeview", rowheight=23)

        self.status = tk.StringVar()
        self.identity = tk.StringVar()
        self.source_identity = tk.StringVar()
        self.project_label = tk.StringVar()
        self.go_to = tk.StringVar()
        self.roll_delta = tk.StringVar(value="1")
        self.field_view = tk.StringVar(value="both")
        self.row_ownership = ()
        self.field_buttons = {}

        self._build_header()
        self._build_review()
        self._build_strip()
        self._build_cut_workspace()
        ttk.Label(root, textvariable=self.status, anchor="w", wraplength=920).pack(fill="x", padx=18)
        root.bind("<Alt-Left>", lambda event: self.move(-1))
        root.bind("<Alt-Right>", lambda event: self.move(1))
        root.protocol("WM_DELETE_WINDOW", self._close)
        self.refresh(sync_editors=True)

    def _build_header(self):
        header = tk.Frame(self.root, bg=INK, padx=16, pady=8)
        header.pack(fill="x")
        tk.Label(header, text="FrameCadence", bg=INK, fg=WHITE,
                 font=("TkDefaultFont", 18, "bold")).pack(side="left")
        tk.Label(header, textvariable=self.project_label, bg=INK, fg=ACCENT,
                 padx=16).pack(side="left")
        actions = (
            ("Open project…", self.open_dialog), ("Save project…", self.save_dialog),
            ("Export frame…", self.export_dialog), ("Inspect reference…", self.reference_dialog),
            ("Colour proof…", self.open_colour_proof),
        )
        for label, command in reversed(actions):
            ttk.Button(header, text=label, command=command).pack(side="right", padx=2)

    def open_colour_proof(self):
        from ..lab import LabWindow
        return LabWindow(self.root, self.session.project, self.session.cursor)

    def _build_review(self):
        review = ttk.Frame(self.root, padding=(14, 6))
        review.pack(fill="x")
        program = ttk.LabelFrame(review, text="Program frame")
        source = ttk.LabelFrame(review, text="Source film frame")
        evidence = ttk.LabelFrame(review, text="Scan order and row ownership")
        for frame in (program, source):
            frame.pack(side="left", fill="y", padx=4)
        evidence.pack(side="left", fill="both", expand=True, padx=4)
        self.program_canvas = tk.Canvas(program, width=197, height=108, bg=INK,
                                        borderwidth=0, highlightthickness=0)
        self.program_canvas.pack(padx=6, pady=2)
        self.program_canvas.bind("<Button-1>", self.read_program_row)
        self.program_image = self.program_canvas
        self.row_readout = ttk.Label(program, text="", wraplength=200)
        self.row_readout.pack(padx=5)
        field_box = ttk.Frame(program)
        field_box.pack(pady=(2, 0))
        ttk.Label(field_box, text="Field development").pack(anchor="w")
        for key, label in FIELD_VIEWS:
            button = ttk.Radiobutton(field_box, text=label, value=key,
                                     variable=self.field_view, command=self.show_program)
            button.pack(anchor="w")
            self.field_buttons[key] = button
        self.field_note = ttk.Label(field_box, text="", wraplength=200, foreground=MUTED)
        self.field_note.pack(anchor="w", pady=(3, 0))
        ttk.Label(program, textvariable=self.identity).pack(padx=5)
        self.source_image = tk.Label(source, bg=INK)
        self.source_image.pack(padx=6, pady=2)
        ttk.Label(source, textvariable=self.source_identity).pack(padx=5)

        nav = ttk.Frame(program)
        nav.pack()
        ttk.Button(nav, text="−1", width=4, command=lambda: self.move(-1)).pack(side="left")
        entry = ttk.Entry(nav, textvariable=self.go_to, width=7)
        entry.pack(side="left", padx=3)
        entry.bind("<Return>", self.jump)
        ttk.Button(nav, text="Go", width=4, command=self.jump).pack(side="left")
        ttk.Button(nav, text="+1", width=4, command=lambda: self.move(1)).pack(side="left", padx=3)

        source_nav = ttk.Frame(source)
        source_nav.pack()
        ttk.Button(source_nav, text="Previous", command=lambda: self.move_source(-1)).pack(side="left")
        ttk.Button(source_nav, text="Next", command=lambda: self.move_source(1)).pack(side="left")
        self.fields = ttk.Treeview(evidence, columns=("field", "unit", "frame", "rows", "take"),
                                   show="headings", height=3, selectmode="none")
        for column, label, width in (("field", "Scan", 60), ("unit", "Source tick", 77),
                                      ("frame", "Film frame", 72), ("rows", "Raster rows", 84),
                                      ("take", "Occurrence", 90)):
            self.fields.heading(column, text=label)
            self.fields.column(column, width=width, anchor="center", stretch=True)
        self.fields.pack(fill="x")
        self.source_clock = ttk.Label(evidence)
        self.source_clock.pack(anchor="w", pady=(7, 0))
        self.program_clock = ttk.Label(evidence)
        self.program_clock.pack(anchor="w")

    def _build_strip(self):
        bar = ttk.Frame(self.root, padding=(18, 0, 18, 4))
        bar.pack(fill="x")
        ttk.Label(bar, text="Program strip").pack(side="left")
        ttk.Button(bar, text="Next cut", command=lambda: self.jump_cut(1)).pack(side="right")
        ttk.Button(bar, text="Previous cut", command=lambda: self.jump_cut(-1)).pack(side="right", padx=4)
        self.strip = tk.Canvas(self.root, bg=INK, height=104, highlightthickness=0)
        self.strip.pack(fill="x", padx=18)
        self.strip.bind("<Configure>", lambda event: self.draw_strip())
        self.strip.bind("<Button-1>", self.strip_click)

    def _build_cut_workspace(self):
        workspace = ttk.Frame(self.root, padding=(14, 6))
        workspace.pack(fill="both", expand=True)
        cut_list = ttk.LabelFrame(workspace, text="Cut list")
        cut_list.pack(side="left", fill="both", expand=True, padx=4)
        self.cuts = ttk.Treeview(cut_list, columns=("shot", "reel", "first", "last", "speed"),
                                 show="headings", height=5, selectmode="browse")
        for column, label, width in (("shot", "Shot", 105), ("reel", "Reel", 45),
                                      ("first", "In", 45), ("last", "Out (excl.)", 70),
                                      ("speed", "Speed", 65)):
            self.cuts.heading(column, text=label)
            self.cuts.column(column, width=width, anchor="center", stretch=True)
        scrollbar = ttk.Scrollbar(cut_list, orient="vertical", command=self.cuts.yview)
        self.cuts.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        self.cuts.pack(fill="both", expand=True)
        self.cuts.bind("<ButtonRelease-1>", self.select_cut)
        self.cuts.bind("<Return>", self.select_cut)
        self.cuts.bind("<KeyRelease-Up>", self.select_cut)
        self.cuts.bind("<KeyRelease-Down>", self.select_cut)
        roll = ttk.Frame(cut_list)
        roll.pack(fill="x", pady=(4, 0))
        ttk.Label(roll, text="Roll following cut by").pack(side="left")
        roll_entry = ttk.Entry(roll, width=5, textvariable=self.roll_delta)
        roll_entry.pack(side="left", padx=4)
        roll_entry.bind("<Return>", self.apply_roll)
        self.roll_button = ttk.Button(roll, text="Roll", command=self.apply_roll)
        self.roll_button.pack(side="left")

        notebooks = ttk.Notebook(workspace)
        notebooks.pack(side="left", fill="both", expand=True, padx=4)
        shot_tab = ttk.Frame(notebooks, padding=(10, 5))
        reel_tab = ttk.Frame(notebooks, padding=(10, 5))
        notebooks.add(shot_tab, text="Shot edit")
        notebooks.add(reel_tab, text="Reel cadence")
        self.shot_form = {key: tk.StringVar() for key in ("id", "reel", "start", "length", "speed")}
        labels = ("Shot ID", "Source reel", "Source in (native ticks)", "Length (program frames)", "Speed ×")
        for row, (label, value) in enumerate(zip(labels, self.shot_form.values())):
            field = self._form_row(shot_tab, row, label, value, key=label == "Source reel")
            if label == "Source reel":
                self.shot_reel_chooser = field
            if label == "Shot ID":
                self.shot_id_entry = field
        self.shot_button = ttk.Button(shot_tab, text="Apply shot", command=self.apply_shot)
        self.shot_button.grid(row=5, column=1, sticky="e", pady=4)
        ttk.Button(shot_tab, text="New shot", command=self.new_shot).grid(row=5, column=0, sticky="w")
        self.reel_form = {key: tk.StringVar() for key in ("id", "cadence", "first")}
        self.reel_chooser = self._form_row(reel_tab, 0, "Source reel", self.reel_form["id"], key=True)
        self.reel_chooser.bind("<<ComboboxSelected>>", lambda event: self.load_reel_form(self.reel_form["id"].get()))
        self._form_row(reel_tab, 1, "Fields per film frame", self.reel_form["cadence"])
        self._form_row(reel_tab, 2, "First field", self.reel_form["first"], key=True)["values"] = ("top", "bottom")
        ttk.Label(reel_tab, text="Enter 2 and 3 counts separated by spaces.\nLeave blank for progressive frames.").grid(
            row=3, column=0, columnspan=2, sticky="w", pady=4)
        self.reel_button = ttk.Button(reel_tab, text="Apply reel", command=self.apply_reel)
        self.reel_button.grid(row=4, column=1, sticky="e")

    def _form_row(self, parent, row, label, variable, key=False):
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky="w", padx=(0, 10), pady=2)
        if key:
            widget = ttk.Combobox(parent, textvariable=variable, state="readonly", width=19)
        else:
            widget = ttk.Entry(parent, textvariable=variable, width=22)
        widget.grid(row=row, column=1, sticky="ew", pady=2)
        parent.columnconfigure(1, weight=1)
        return widget

    def _set_image(self, key, label, rgb):
        image = tk.PhotoImage(data=ppm(rgb), format="PPM", master=self.root)
        self.images[key] = image
        label.configure(image=image)

    def _show_source(self):
        sample = self.session.sample
        reel = self.session.project.reel(sample.reel_id)
        self._set_image("source", self.source_image, raster(reel, self.session.source_frame))
        self.source_identity.set(f"{reel.id}  ·  Film {self.session.source_frame}  ·  {reel.fps} fps")

    def show_program(self):
        """Render the program frame under the current field development mode.

        The two-field render is the untouched conform image; a single-field
        development fills missing rows from that field alone and records which
        rows were scanned versus filled. Switching modes never moves the cursor.
        """
        project = self.session.project
        sample = self.session.sample
        mode = self.field_view.get()
        canvas = self.program_canvas
        canvas.delete("all")
        self.row_ownership = ()
        if mode == "both" or not sample.fields:
            image = tk.PhotoImage(data=ppm(render(project, sample)), format="PPM", master=self.root)
        else:
            reel = project.reel(sample.reel_id)
            rgb, ownership = develop_field(reel, sample.fields, mode)
            image = tk.PhotoImage(data=ppm(rgb), format="PPM", master=self.root)
            self.row_ownership = ownership
            for item in ownership:
                color = SCAN_MARK if item.scanned else FILL_MARK
                canvas.create_line(0, item.row, 3, item.row, fill=color, width=1, tags="mark")
        self.images["program"] = image
        canvas.create_image(5, 0, anchor="nw", image=image, tags="picture")
        self._describe_field_mode()
        self.row_readout.configure(text="")

    def _describe_field_mode(self):
        sample = self.session.sample
        mode = self.field_view.get()
        if not sample.fields:
            self.field_note.configure(text="Progressive frame: one scan owns every row.")
            return
        if mode == "both":
            self.field_note.configure(
                text="Both fields assembled; every row is the row its own field scanned.")
            return
        field = next(item for item in sample.fields if item.parity == mode)
        kind = "synthetic tail fill" if field.synthetic else f"film {field.frame}"
        self.field_note.configure(text=(
            f"{mode.capitalize()} field alone ({kind}, tick {field.unit}). "
            f"Green ticks: real {mode} scan rows. Orange ticks: rows filled only "
            "from this field; the opposite field is never sampled."
        ))

    def read_program_row(self, event):
        if not self.row_ownership:
            self.row_readout.configure(
                text="Both-field view: every row is the row its own capture field scanned.")
            return
        row = min(max(event.y, 0), 107)
        item = self.row_ownership[row]
        if item.scanned:
            text = f"Row {row}: real {self.field_view.get()} scan row."
        elif item.tail_fill:
            text = f"Row {row}: filled — synthetic tail field, rebuilt from its own nearest scan row {item.sources[0]}."
        elif len(item.sources) == 1:
            text = f"Row {row}: filled from this field's edge scan row {item.sources[0]}."
        else:
            text = f"Row {row}: filled by averaging this field's scan rows {item.sources[0]} and {item.sources[1]}."
        self.row_readout.configure(text=text)

    def refresh(self, sync_editors=False):
        project = self.session.project
        sample = self.session.sample
        self.project_label.set(f"{project.title}{' *' if self.session.dirty else ''}  ·  {project.fps} fps")
        self.go_to.set(str(sample.output))
        self.identity.set(f"Frame {sample.output}  ·  {sample.shot_id}")
        for key, button in self.field_buttons.items():
            if not sample.fields:
                button.state(["disabled"])
            else:
                button.state(["!disabled"])
        if not sample.fields and self.field_view.get() != "both":
            self.field_view.set("both")
        self.show_program()
        self._show_source()
        children = self.fields.get_children()
        if children:
            self.fields.delete(*children)
        if not sample.fields:
            self.fields.insert("", "end", iid="frame",
                               values=("Frame", int(sample.cursor), sample.frame, "All", "—"))
        for index, field in enumerate(sample.fields):
            rows = "Even" if field.parity == "top" else "Odd"
            take = "Tail fill" if field.synthetic else field.occurrence
            self.fields.insert("", "end", iid=f"field-{index}",
                               values=(field.parity, field.unit, field.frame, rows, take))
        if sample.fields and self.field_view.get() != "both":
            selected = next(index for index, field in enumerate(sample.fields)
                            if field.parity == self.field_view.get())
            self.fields.selection_set(f"field-{selected}")
            self.fields.focus(f"field-{selected}")
        else:
            self.fields.selection_remove(self.fields.selection())
        self.source_clock.configure(text=f"Source cursor {sample.cursor} native ticks")
        self.program_clock.configure(text=f"Program {sample.seconds} s  ·  Shot offset {sample.local}")
        self._fill_cuts()
        self.draw_strip()
        if sync_editors or self.selected_shot != sample.shot_id:
            self.load_shot_form(sample.shot_id)
            self.load_reel_form(sample.reel_id)

    def _fill_cuts(self):
        timeline = self.session.timeline
        selected = self.session.sample.shot_id
        for index, shot in enumerate(self.session.project.shots):
            values = (shot.id, shot.reel_id, timeline.boundaries[index],
                      timeline.boundaries[index + 1], str(shot.speed))
            if self.cuts.exists(shot.id):
                self.cuts.item(shot.id, values=values)
            else:
                self.cuts.insert("", "end", iid=shot.id, values=values)
            self.cuts.move(shot.id, "", index)
        present = timeline.by_shot
        for child in self.cuts.get_children():
            if child not in present:
                self.cuts.delete(child)
        self.cuts.selection_set(selected)
        self.cuts.focus(selected)
        self.cuts.see(selected)
        last = self.session.project.shots[-1].id
        self.roll_button.state(["disabled" if selected == last else "!disabled"])

    def draw_strip(self):
        self.strip.delete("all")
        self.strip_cells.clear()
        timeline = self.session.timeline
        columns = min(13, max(1, self.strip.winfo_width() // 82))
        first = max(0, min(self.session.cursor - columns // 2, self.session.project.length - columns))
        for column, frame in enumerate(range(first, min(first + columns, self.session.project.length))):
            sample = timeline.sample(frame)
            x = 5 + column * 82
            selected = frame == self.session.cursor
            fill = ACCENT if selected else "#d7e5e7" if frame in timeline.cuts else "#30434b"
            foreground = INK if selected or frame in timeline.cuts else WHITE
            self.strip.create_rectangle(x, 7, x + 76, 96, fill=fill, outline="")
            self.strip.create_text(x + 38, 22, text=f"#{frame}", fill=foreground)
            self.strip.create_text(x + 38, 48, text=f"{sample.reel_id} / {sample.frame}"[:13], fill=foreground)
            detail = "/".join(str(item.frame) for item in sample.fields)
            self.strip.create_text(x + 38, 71, text=(detail or "Frame")[:13], fill=foreground)
            if frame in timeline.cuts:
                self.strip.create_text(x + 38, 86, text="CUT", fill=foreground, font=("TkDefaultFont", 8))
            self.strip_cells.append((x, x + 76, frame))

    def strip_click(self, event):
        for left, right, frame in self.strip_cells:
            if left <= event.x <= right:
                self.seek(frame)
                break

    def seek(self, frame):
        self.session.seek(frame)
        self.refresh()

    def move(self, delta):
        self.seek(self.session.cursor + delta)

    def move_source(self, delta):
        self.session.step_source(delta)
        self._show_source()

    def jump(self, event=None):
        self._perform(lambda: self.seek(int(self.go_to.get())), "")

    def jump_cut(self, direction):
        self.session.seek_cut(direction)
        self.refresh()

    def select_cut(self, event=None):
        selection = self.cuts.selection()
        if selection:
            self.seek(self.session.timeline.by_shot[selection[0]])

    def new_shot(self):
        self.selected_shot = None
        self.shot_id_entry.configure(state="normal")
        defaults = ("", self.session.sample.reel_id, "0", "1", "1")
        for var, value in zip(self.shot_form.values(), defaults):
            var.set(value)
        self.shot_id_entry.focus_set()

    def load_shot_form(self, shot_id):
        shot = self.session.project.shot(shot_id)
        self.selected_shot = shot_id
        self.shot_reel_chooser["values"] = tuple(reel.id for reel in self.session.project.reels)
        values = (shot.id, shot.reel_id, str(shot.start), str(shot.length), str(shot.speed))
        for var, value in zip(self.shot_form.values(), values):
            var.set(value)
        self.shot_id_entry.configure(state="readonly")

    def load_reel_form(self, reel_id):
        reel = self.session.project.reel(reel_id)
        self.selected_reel = reel.id
        self.reel_chooser["values"] = tuple(item.id for item in self.session.project.reels)
        self.reel_form["id"].set(reel.id)
        self.reel_form["cadence"].set(" ".join(map(str, reel.cadence)))
        self.reel_form["first"].set(reel.first)

    def _perform(self, action, message):
        try:
            action()
        except (ValueError, OSError) as error:
            self.status.set(str(error))
            return False
        self.status.set(message)
        return True

    def apply_shot(self):
        def update():
            values = {key: value.get().strip() for key, value in self.shot_form.items()}
            if self.selected_shot is None and values["id"] in self.session.timeline.by_shot:
                raise ValueError("That shot ID is already used.")
            shot = Shot(values["id"], values["reel"], rational(values["start"]),
                        int(values["length"]), rational(values["speed"]))
            self.session.write_shot(shot)
            self.refresh(sync_editors=True)
        self._perform(update, "Shot applied.")

    def apply_reel(self):
        def update():
            reel = self.session.project.reel(self.selected_reel)
            counts = tuple(int(value) for value in self.reel_form["cadence"].get().split())
            self.session.write_reel(replace(reel, cadence=counts, first=self.reel_form["first"].get()))
            self.refresh(sync_editors=True)
        self._perform(update, "Reel interpretation applied to every use.")

    def apply_roll(self, event=None):
        def update():
            self.session.roll(self.session.sample.shot_id, int(self.roll_delta.get()))
            self.refresh(sync_editors=True)
        self._perform(update, "Cut rolled. The later right-shot samples stay aligned.")

    def _allow_discard(self):
        return not self.session.dirty or messagebox.askyesno(
            "Unsaved edits", "Discard changes since the last save?", parent=self.root)

    def _close(self):
        if self._allow_discard():
            self.root.destroy()

    def open_dialog(self):
        if self._allow_discard():
            path = filedialog.askopenfilename(filetypes=[("FrameCadence project", "*.json")], parent=self.root)
            if path:
                self.open_path(path)

    def open_path(self, path):
        def open_project():
            self.session.open(path)
            self.refresh(sync_editors=True)
        self._perform(open_project, "Project opened.")

    def save_dialog(self):
        path = filedialog.asksaveasfilename(defaultextension=".json", parent=self.root)
        if path:
            self.save_path(path)

    def save_path(self, path):
        if self._perform(lambda: self.session.save(path), "Project saved."):
            self.refresh()

    def export_dialog(self):
        path = filedialog.asksaveasfilename(defaultextension=".zip", parent=self.root)
        if path:
            self.export_path(path)

    def export_path(self, path):
        self._perform(lambda: self.session.export(path), "Frame reference exported.")

    def reference_dialog(self):
        path = filedialog.askopenfilename(filetypes=[("Frame reference", "*.zip")], parent=self.root)
        if path:
            self._perform(lambda: self.show_reference(path), "Reference digest verified.")

    def show_reference(self, path):
        record, image = read_reference(path)
        view = tk.Toplevel(self.root)
        view.title("Frame reference")
        view.configure(bg=PAPER)
        label = ttk.Label(view, padding=12)
        label.image = tk.PhotoImage(data=image, format="PPM", master=view)
        label.configure(image=label.image)
        label.pack()
        heading = f'{record["shot"]}  ·  Program {record["program_frame"]}  ·  Reel {record["reel"]} / Film {record["source_frame"]}'
        ttk.Label(view, text=heading, padding=8).pack()
        ttk.Label(view, text="SHA-256  " + record["image_sha256"], padding=8).pack()
        return view
