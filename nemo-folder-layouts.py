"""Folder Layouts for Nemo.

Remembers list-view columns (which, order, width), sort order and view type
per *kind* of folder, rather than per individual folder.

How a folder gets its layout, first match wins:
  1. the nearest folder (itself or a parent) you assigned from the
     right-click > Folder Layout menu
  2. your Music / Videos / Pictures / Documents folders and all below them
  3. elsewhere, whichever file type makes up most of the folder
  4. General

Rearranging things in Nemo updates the layout in use. Nemo itself is not
modified. Settings: ~/.config/nemo-folder-layouts/layouts.json
"""

import ctypes
import json
import mimetypes
import os
import sys
import traceback

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, Gio, GLib, GObject, Gtk, Nemo  # noqa: E402

CONFIG_FILE = os.path.join(
    GLib.get_user_config_dir(), "nemo-folder-layouts", "layouts.json"
)
MEDIA = "NemoPython::"  # prefix of columns supplied by nemo-media-columns

KINDS = [
    ("music", "Music"),
    ("videos", "Videos"),
    ("pictures", "Pictures"),
    ("documents", "Documents"),
    ("general", "General"),
]
# Starting columns until you arrange your own. Missing columns are skipped.
SEEDS = {
    "music": ["name"]
    + [MEDIA + c + "_column" for c in ("tracknumber", "title", "artist", "album", "length")],
    "videos": ["name", "size", MEDIA + "length_column", MEDIA + "pixeldimensions_column"],
    "pictures": ["name", "size", MEDIA + "pixeldimensions_column",
                 MEDIA + "exif_datetime_original_column"],
}
XDG = [
    ("music", GLib.UserDirectory.DIRECTORY_MUSIC),
    ("videos", GLib.UserDirectory.DIRECTORY_VIDEOS),
    ("pictures", GLib.UserDirectory.DIRECTORY_PICTURES),
    ("documents", GLib.UserDirectory.DIRECTORY_DOCUMENTS),
]
SCAN_LIMIT = 300     # entries looked at when working out a folder's type
MAJORITY = 0.6       # share of entries that must be one type
VIEW_ACTIONS = {"list": "ListView", "icon": "IconView", "compact": "CompactView"}
DOC_TYPES = ("application/pdf", "application/msword", "application/rtf", "application/epub")


def log_errors(func):
    """Never let a bug here disturb Nemo; print it instead."""
    def wrapper(*args):
        try:
            return func(*args)
        except Exception:
            print("nemo-folder-layouts:", file=sys.stderr)
            traceback.print_exc()
            return None
    return wrapper


# --- GTK helpers -----------------------------------------------------------

_gobject = ctypes.CDLL("libgobject-2.0.so.0")
_gobject.g_object_get_data.restype = ctypes.c_char_p
_gobject.g_object_get_data.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
_capsule = ctypes.pythonapi.PyCapsule_GetPointer
_capsule.restype = ctypes.c_void_p
_capsule.argtypes = [ctypes.py_object, ctypes.c_char_p]


def get_string_data(obj, key):
    """Nemo tags columns with an id that PyGObject can't read directly."""
    value = _gobject.g_object_get_data(_capsule(obj.__gpointer__, None), key)
    return value.decode() if value else None


def descendants(widget):
    yield widget
    if isinstance(widget, Gtk.Container):
        children = []
        widget.forall(children.append)
        for child in children:
            yield from descendants(child)


def ancestor(widget, type_name):
    while widget is not None and widget.__gtype__.name != type_name:
        widget = widget.get_parent()
    return widget


def find(widget, test):
    return next((w for w in descendants(widget) if test(w)), None)


def is_view(widget):
    return widget.__gtype__.name in ("NemoListView", "NemoIconView")


def view_actions(window):
    """The View menu's Icons/List/Compact actions, keyed by action name."""
    found = {}

    def walk(shell):
        for item in shell.get_children():
            if not isinstance(item, Gtk.MenuItem):
                continue
            action = item.get_related_action()
            if action is not None and action.get_name() in VIEW_ACTIONS.values():
                found[action.get_name()] = action
            if item.get_submenu() is not None:
                walk(item.get_submenu())

    for widget in descendants(window):
        if isinstance(widget, Gtk.MenuBar):
            walk(widget)
    return found


# --- Settings and folder types ---------------------------------------------

class Store:
    def __init__(self):
        self.data = {}
        try:
            with open(CONFIG_FILE, encoding="utf-8") as f:
                self.data = json.load(f)
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as e:
            print("nemo-folder-layouts: ignoring unreadable settings:", e, file=sys.stderr)
            try:
                os.replace(CONFIG_FILE, CONFIG_FILE + ".bad")
            except OSError:
                pass
        if not isinstance(self.data, dict):
            self.data = {}
        self.data.setdefault("locked", False)
        self.layouts = self.data.setdefault("layouts", {})
        self.folders = self.data.setdefault("folders", {})
        self.timer = 0

    def save_soon(self):
        if not self.timer:
            self.timer = GLib.timeout_add(300, self.save)

    @log_errors
    def save(self):
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0
        os.makedirs(os.path.dirname(CONFIG_FILE), exist_ok=True)
        tmp = CONFIG_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f, indent=2, ensure_ascii=False)
        os.replace(tmp, CONFIG_FILE)
        return False

    def layout(self, key):
        return self.layouts.setdefault(key, {})

    def resolve(self, uri):
        """Return (layout key, why) for a folder, or None to leave it alone."""
        path = Gio.File.new_for_uri(uri).get_path()
        if path is None or uri.startswith(("trash:", "recent:", "x-nemo", "favorites:")):
            return None
        chain = [path]
        while os.path.dirname(chain[-1]) != chain[-1]:
            chain.append(os.path.dirname(chain[-1]))
        for folder in chain:
            if folder in self.folders:
                return self.folders[folder], "assigned" if folder == path else "from " + folder
        home = GLib.get_home_dir()
        known = {GLib.get_user_special_dir(d): kind for kind, d in XDG}
        known.pop(None, None)
        known.pop(home, None)   # xdg uses $HOME for folders that don't exist
        for folder in chain:
            if folder in known:
                return known[folder], "automatic"
        # Reading a remote folder twice would be slow, so only sniff local ones
        kind = self.sniff(path) if uri.startswith("file:") else None
        return kind or "general", "automatic"

    @staticmethod
    def sniff(path):
        counts, total = {}, 0
        try:
            with os.scandir(path) as entries:
                for entry in entries:
                    if entry.name.startswith("."):
                        continue
                    total += 1
                    kind = None if entry.is_dir() else Store.kind_of(entry.name)
                    counts[kind] = counts.get(kind, 0) + 1
                    if total >= SCAN_LIMIT:
                        break
        except OSError:
            return None
        counts.pop(None, None)
        if not counts:
            return None
        best = max(counts, key=counts.get)
        return best if counts[best] >= total * MAJORITY else None

    @staticmethod
    def kind_of(name):
        mime = mimetypes.guess_type(name)[0] or ""
        for prefix, kind in (("audio/", "music"), ("video/", "videos"), ("image/", "pictures")):
            if mime.startswith(prefix):
                return kind
        if mime.startswith(DOC_TYPES) or "officedocument" in mime or "opendocument" in mime:
            return "documents"
        return None


for _ext in ("flac", "opus", "m4a", "ogg", "oga", "wma", "ape", "wv", "aac"):
    mimetypes.add_type("audio/" + _ext, "." + _ext)
for _ext in ("mkv", "webm", "m4v", "flv", "wmv", "avi"):
    mimetypes.add_type("video/" + _ext, "." + _ext)
for _ext in ("webp", "heic", "avif", "cr2", "nef", "arw", "dng"):
    mimetypes.add_type("image/" + _ext, "." + _ext)


def nemo_default_columns():
    settings = Gio.Settings.new("org.nemo.list-view")
    visible = settings.get_strv("default-visible-columns")
    order = settings.get_strv("default-column-order")
    return [c for c in order if c in visible] + [c for c in visible if c not in order]


def starting_columns(key):
    return list(SEEDS.get(key) or nemo_default_columns())


# --- One tab ---------------------------------------------------------------

class Tab:
    """Applies layouts to, and learns them from, one Nemo tab."""

    def __init__(self, store, slot):
        self.store, self.slot = store, slot
        self.uri = self.key = self.view = self.tree = None
        self.viewed_uri = None   # folder whose view type has been settled
        self.settled_view = None
        self.retries = 0
        self.switching = False   # True while we, not the user, change the view
        self.watching = False
        self.fresh = False       # True if the columns shown are Nemo's own choice
        self.armed = False       # True once changes can only come from the user
        self.apply_id = self.learn_id = self.later_id = 0
        self.hooked = set()      # ids of objects already connected
        self.keep = []           # keeps those ids from being reused
        slot.connect("parent-set", self.on_parent_set)

    def on_parent_set(self, slot, _old_parent):
        if slot.get_parent() is None:
            self.release()       # tab closed; holding on would leak it

    def release(self):
        self.armed = False
        for source in (self.apply_id, self.learn_id):
            if source:
                GLib.source_remove(source)
        self.apply_id = self.learn_id = 0
        self.cancel_later()
        self.slot = self.view = self.tree = self.settled_view = None
        self.keep = []

    def once(self, obj):
        if id(obj) in self.hooked:
            return False
        self.hooked.add(id(obj))
        self.keep.append(obj)
        return True

    # Loading

    def location_changed(self, uri):
        self.uri = uri
        self.retries = 6
        self.cancel_later()
        self.schedule_apply()

    def on_begin_loading(self, _view):
        self.fresh = True
        self.schedule_apply()

    def schedule_apply(self, *_):
        self.armed = False
        if not self.apply_id and self.slot is not None:
            # Runs once Nemo finishes setting the folder up, before it redraws
            self.apply_id = GLib.idle_add(self.apply, priority=GLib.PRIORITY_HIGH_IDLE)

    @log_errors
    def apply(self):
        self.apply_id = 0
        view = find(self.slot, is_view)
        if view is None:
            return False
        if view is not self.view:
            self.adopt_view(view)
        resolved = self.store.resolve(self.uri)
        self.key = resolved[0] if resolved else None
        if self.key is None:
            return False
        layout = self.store.layout(self.key)
        if self.settle_view_type(layout):
            return False         # Nemo is swapping the view; we'll be back
        if self.tree is not None:
            self.apply_columns(layout)
        self.armed = True
        return False

    def adopt_view(self, view):
        self.hooked.clear()
        self.keep = []
        self.view = view
        self.fresh = True        # a new view has just loaded Nemo's own settings
        self.tree = None
        view.connect("begin-loading", self.on_begin_loading)
        if not self.watching:    # the container outlives the views put in it
            view.get_parent().connect("add", self.schedule_apply)
            self.watching = True
        if view.__gtype__.name == "NemoListView":
            self.tree = find(view, lambda w: isinstance(w, Gtk.TreeView))
            self.tree.connect("columns-changed", self.schedule_learn)
            self.tree.get_model().connect("sort-column-changed", self.schedule_learn)

    # View type

    def view_type(self):
        if self.tree is not None:
            return "list"
        # Icon and compact are the same widget, so ask the View menu which it is
        action = self.view_action("compact")
        return "compact" if action is not None and action.get_active() else "icon"

    def view_action(self, name):
        if self.slot is None or not self.slot.get_mapped():
            return None          # the menu describes the tab in front, not this one
        return view_actions(self.slot.get_toplevel()).get(VIEW_ACTIONS.get(name))

    def settle_view_type(self, layout):
        """Learn or restore list/icon/compact. True if a switch was started."""
        same_folder = self.viewed_uri == self.uri
        new_view = self.settled_view is not self.view
        self.viewed_uri, self.settled_view = self.uri, self.view
        if same_folder:
            if new_view and not self.switching:
                self.later(self.learn_view_type)    # the user picked it
            self.switching = False
            return False
        self.switching = False
        wanted = layout.get("view")
        if wanted is None:
            return False
        if (wanted == "list") != (self.tree is not None):
            switched = self.switch_view(wanted)
            self.later(self.correct_view_type)
            return switched
        if wanted != "list":
            self.later(self.correct_view_type)
        return False

    def later(self, callback):
        """Nemo updates its View menu shortly after showing the view."""
        self.cancel_later()
        self.later_id = GLib.timeout_add(300, self.run_later, callback)

    def cancel_later(self):
        if self.later_id:
            GLib.source_remove(self.later_id)
            self.later_id = 0

    @log_errors
    def run_later(self, callback):
        self.later_id = 0
        if self.key is not None and self.slot is not None and self.slot.get_mapped():
            callback()
        return False

    def learn_view_type(self):
        if not self.store.data["locked"]:
            self.store.layout(self.key)["view"] = self.view_type()
            self.store.save_soon()

    def correct_view_type(self):
        wanted = self.store.layout(self.key).get("view")
        if wanted and wanted != self.view_type() and self.retries > 0:
            # Nemo drops a switch made while it is still finishing a load,
            # so check back until it has taken effect
            self.retries -= 1
            self.switch_view(wanted)
            self.later(self.correct_view_type)

    def switch_view(self, wanted):
        action = self.view_action(wanted)
        if action is None:
            return False
        if action.get_active():
            return False         # menu still describes the last folder
        self.switching = True
        action.activate()
        return True

    # Columns

    def columns(self):
        """All columns in their current order, as {id: column}."""
        return {get_string_data(c, b"column-id") or c.get_title(): c
                for c in self.tree.get_columns()}

    def apply_columns(self, layout):
        columns = self.columns()
        for col in columns.values():
            if self.once(col):
                col.connect("notify::fixed-width", self.on_width)
                col.connect("notify::visible", self.schedule_learn)
                col.get_button().connect("event", self.on_header_event)

        wanted = layout.get("columns")
        if not wanted:
            wanted = self.arranged_by_hand(columns) if self.fresh else None
            if wanted and self.key != "general" and not self.store.data["locked"]:
                layout["columns"] = wanted
                self.store.save_soon()
            elif not wanted:
                wanted = starting_columns(self.key)
        self.fresh = False
        if wanted:
            wanted = [c for c in wanted if c in columns]
            if "name" not in wanted:
                wanted.insert(0, "name")
            previous = None
            for cid in wanted:
                self.place(columns[cid], previous)
                previous = columns[cid]
            for cid, col in columns.items():
                if col.get_visible() != (cid in wanted):
                    col.set_visible(cid in wanted)

        widths = layout.get("widths", {})
        for cid, col in columns.items():
            width = widths.get(cid, -1)
            if col.get_fixed_width() != width:
                col.set_fixed_width(width)

        sort = layout.get("sort")
        if sort and sort[0] in columns:
            target = (columns[sort[0]].get_sort_column_id(),
                      Gtk.SortType.DESCENDING if sort[1] else Gtk.SortType.ASCENDING)
            model = self.tree.get_model()
            if tuple(model.get_sort_column_id()) != target:
                model.set_sort_column_id(*target)

    def place(self, col, previous):
        order = self.tree.get_columns()
        at = order.index(col)
        if (order[at - 1] if at else None) is not previous:
            self.tree.move_column_after(col, previous)

    @staticmethod
    def arranged_by_hand(columns):
        """Columns previously set up in Nemo, if they aren't just its defaults."""
        shown = [cid for cid, col in columns.items() if col.get_visible()]
        return shown if set(shown) != set(nemo_default_columns()) else None

    # Learning

    def can_learn(self):
        return self.armed and self.key is not None and not self.store.data["locked"]

    def on_width(self, col, _pspec):
        if self.can_learn() and col.get_fixed_width() > 0:
            cid = get_string_data(col, b"column-id") or col.get_title()
            self.store.layout(self.key).setdefault("widths", {})[cid] = col.get_fixed_width()
            self.store.save_soon()

    def schedule_learn(self, *_):
        if self.can_learn() and not self.learn_id:
            self.learn_id = GLib.idle_add(self.learn)

    @log_errors
    def learn(self):
        self.learn_id = 0
        if not self.can_learn() or self.tree is None:
            return False         # the change came from moving to another folder
        columns = self.columns()
        layout = self.store.layout(self.key)
        layout["columns"] = [cid for cid, col in columns.items() if col.get_visible()]
        sort_id, order = self.tree.get_model().get_sort_column_id()
        for cid, col in columns.items():
            if col.get_sort_column_id() == sort_id:
                layout["sort"] = [cid, order == Gtk.SortType.DESCENDING]
        self.store.save_soon()
        return False

    # Nemo ticks the header menu from its own per-folder record, so correct it

    def on_header_event(self, _button, event):
        if event.type == Gdk.EventType.BUTTON_PRESS and event.get_button()[1] == 3:
            GLib.idle_add(self.fix_header_menu)
        return False

    @log_errors
    def fix_header_menu(self):
        menu = Gtk.grab_get_current()
        if not isinstance(menu, Gtk.Menu) or self.tree is None:
            return False
        columns = self.columns()
        for item in menu.get_children():
            cid = get_string_data(item, b"column-name")
            if cid in columns and item.get_active() != columns[cid].get_visible():
                item.set_active(columns[cid].get_visible())
        return False


# --- Nemo hooks ------------------------------------------------------------

class FolderLayouts(GObject.GObject, Nemo.LocationWidgetProvider, Nemo.MenuProvider):
    def __init__(self):
        super().__init__()
        self.store = Store()
        self.tabs = []
        self.nemo_settings = Gio.Settings.new("org.nemo.list-view")
        self.nemo_settings.connect("changed", self.refresh)

    def refresh(self, *_):
        self.tabs = [t for t in self.tabs if t.slot is not None]
        for tab in self.tabs:
            tab.schedule_apply()

    def get_widget(self, uri, window):
        # An invisible marker: where Nemo puts it tells us which tab this is
        marker = Gtk.Box(no_show_all=True)
        marker.connect("parent-set", self.on_marker_placed, uri)
        return marker

    @log_errors
    def on_marker_placed(self, marker, old_parent, uri):
        slot = ancestor(marker, "NemoWindowSlot")
        if old_parent is not None or slot is None:
            return
        self.tabs = [t for t in self.tabs if t.slot is not None]
        tab = next((t for t in self.tabs if t.slot is slot), None)
        if tab is None:
            tab = Tab(self.store, slot)
            self.tabs.append(tab)
        tab.location_changed(uri)

    # Right-click menu

    def get_file_items(self, window, files):
        return []

    def get_background_items(self, window, folder):
        try:
            return self.build_menu(folder.get_uri())
        except Exception:
            traceback.print_exc()
            return []

    def build_menu(self, uri):
        resolved = self.store.resolve(uri)
        if resolved is None:
            return []
        key, why = resolved
        path = Gio.File.new_for_uri(uri).get_path()
        names = dict(KINDS)
        name = names.get(key, "Own layout")
        top = Nemo.MenuItem(name="FolderLayouts::top", label="Folder Layout: " + name)
        menu = Nemo.Menu()
        top.set_submenu(menu)

        def add(ident, label, callback=None, *args):
            item = Nemo.MenuItem(name="FolderLayouts::" + ident, label=label,
                                 sensitive=callback is not None)
            if callback:
                item.connect("activate", lambda _i: callback(*args))
            menu.append_item(item)

        def tick(on):
            return "\u2713 " if on else "    "

        add("why", "Applies here and in subfolders (%s)" % why)
        auto = why == "automatic"
        add("auto", tick(auto) + "Automatic", self.assign, path, None)
        for kind, label in KINDS:
            add(kind, tick(not auto and key == kind) + label, self.assign, path, kind)
        add("own", tick(key not in names) + "Own layout", self.assign_own, path, key)
        add("reset", "Reset \u201c%s\u201d layout" % name, self.reset, key)
        add("lock", tick(self.store.data["locked"]) + "Lock all layouts", self.toggle_lock)
        return [top]

    def assign(self, path, key):
        old = self.store.folders.pop(path, None)
        if key:
            self.store.folders[path] = key
        if old and old not in dict(KINDS) and old not in self.store.folders.values():
            self.store.layouts.pop(old, None)
        self.changed()

    def assign_own(self, path, current):
        own = "folder:" + path
        if current != own:
            self.store.layouts[own] = json.loads(json.dumps(self.store.layout(current)))
            self.assign(path, own)

    def reset(self, key):
        self.store.layouts[key] = {"columns": starting_columns(key)}
        self.changed()

    def toggle_lock(self):
        self.store.data["locked"] = not self.store.data["locked"]
        self.changed()

    def changed(self):
        self.store.save()
        for tab in self.tabs:
            tab.viewed_uri = None
        self.refresh()
