"""`mesh dashboard`: a live terminal dashboard for the cluster."""
from __future__ import annotations

from pathlib import Path
from typing import ClassVar

from rich.text import Text
from textual import on, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import (
    Button,
    DataTable,
    Footer,
    Header,
    Input,
    Label,
    RichLog,
    Static,
    TabbedContent,
    TabPane,
)

from .client import FINISHED, MeshClient, MeshError

STATUS_STYLE = {
    "online": "green", "offline": "red", "pending": "yellow", "approved": "green", "revoked": "dim",
    "queued": "yellow", "scheduled": "cyan", "running": "cyan", "completed": "green", "failed": "red",
    "cancelled": "dim",
}


def styled(value: str) -> Text:
    return Text(value, style=STATUS_STYLE.get(value, ""))


def gib(value: float | None) -> str:
    return "—" if value is None else f"{value / 1024**3:.1f}"


class PromptScreen(ModalScreen[str | None]):
    DEFAULT_CSS = """
    PromptScreen { align: center middle; }
    PromptScreen > Vertical { width: 64; height: auto; border: thick $accent; background: $surface; padding: 1 2; }
    PromptScreen Horizontal { height: auto; margin-top: 1; }
    PromptScreen Button { margin-right: 2; }
    """
    BINDINGS: ClassVar = [Binding("escape", "dismiss_none", "Cancel")]

    def __init__(self, title: str, placeholder: str = "", confirm_only: bool = False):
        super().__init__()
        self.title_text, self.placeholder, self.confirm_only = title, placeholder, confirm_only

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Label(self.title_text)
            if not self.confirm_only:
                yield Input(placeholder=self.placeholder, id="value")
            with Horizontal():
                yield Button("OK", variant="primary", id="ok")
                yield Button("Cancel", id="cancel")

    def _value(self) -> str:
        return "yes" if self.confirm_only else self.query_one("#value", Input).value.strip()

    @on(Input.Submitted)
    def submitted(self) -> None:
        self.dismiss(self._value() or None)

    @on(Button.Pressed)
    def pressed(self, event: Button.Pressed) -> None:
        self.dismiss(self._value() or None if event.button.id == "ok" else None)

    def action_dismiss_none(self) -> None:
        self.dismiss(None)


class MeshDashboard(App):
    TITLE = "MeshCompute"
    # Everything must fit the terminal exactly: one row too many gives the whole screen a scrollbar,
    # and it jumps by a line whenever a tab switch or refresh re-lays it out.
    CSS = """
    #summary { height: 1; padding: 0 1; background: $boost; }
    TabbedContent { height: 1fr; }
    TabbedContent > ContentSwitcher { height: 1fr; }
    TabPane { height: 1fr; padding: 0; }
    #jobs-pane { height: 1fr; }
    #jobs { width: 3fr; }
    #log { width: 2fr; border-left: solid $accent; }
    DataTable { height: 1fr; }
    """
    BINDINGS: ClassVar = [
        Binding("q", "quit", "Quit"),
        Binding("r", "refresh", "Refresh"),
        Binding("1", "tab('machines')", "Machines", show=False),
        Binding("2", "tab('jobs')", "Jobs", show=False),
        Binding("3", "tab('audit')", "Security", show=False),
        Binding("a", "approve", "Approve machine"),
        Binding("x", "revoke", "Revoke machine"),
        Binding("c", "cancel_job", "Cancel job"),
        Binding("d", "download", "Download outputs"),
    ]

    def __init__(self, client: MeshClient, refresh_seconds: float = 3.0):
        super().__init__()
        self.client, self.refresh_seconds = client, refresh_seconds
        self.nodes: dict[str, dict] = {}
        self.jobs: dict[str, dict] = {}
        self.log_job: str | None = None
        self.log_offset = 0
        self._log_partial = ""

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        yield Static("connecting…", id="summary")
        with TabbedContent(initial="machines"):
            with TabPane("Machines [1]", id="machines"):
                yield DataTable(id="nodes", cursor_type="row", zebra_stripes=True)
            with TabPane("Jobs [2]", id="jobs-tab"), Horizontal(id="jobs-pane"):
                yield DataTable(id="jobs", cursor_type="row", zebra_stripes=True)
                yield RichLog(id="log", wrap=True, markup=False, max_lines=5000)
            with TabPane("Security log [3]", id="audit"):
                yield DataTable(id="audit-table", cursor_type="row", zebra_stripes=True)
        yield Footer()

    def on_mount(self) -> None:
        self.sub_title = self.client.url
        self.query_one("#nodes", DataTable).add_columns(
            "Host", "Approval", "Status", "Sharing", "Runtime", "Cores", "RAM GiB", "CPU %")
        self.query_one("#jobs", DataTable).add_columns("Job", "Name", "Status", "Node", "Tries", "Result")
        self.query_one("#audit-table", DataTable).add_columns("When (UTC)", "Actor", "Action", "Target", "Detail")
        self.query_one("#log", RichLog).write("Select a job to see its log.")
        self.set_interval(self.refresh_seconds, self.action_refresh)
        self.action_refresh()

    # ------------------------------------------------------------ data
    def action_refresh(self) -> None:
        self.fetch()

    @work(thread=True, exclusive=True, group="fetch")
    def fetch(self) -> None:
        try:
            nodes, jobs, audit = self.client.nodes(), self.client.jobs(limit=200), self.client.audit(100)
            # Remember which job and offset this log request was for: the selection can change while it runs.
            log_job, log_offset = self.log_job, self.log_offset
            log = (log_job, log_offset, self.client.logs(log_job, log_offset)) if log_job else None
        except MeshError as exc:
            self.call_from_thread(self.query_one("#summary", Static).update, Text(f"⚠ {exc}", style="red"))
            return
        self.call_from_thread(self.show, nodes, jobs, audit, log)

    def show(self, nodes: list[dict], jobs: list[dict], audit: list[dict],
             log: tuple[str, int, tuple[bytes, int, str]] | None) -> None:
        self.nodes = {node["node_id"]: node for node in nodes}
        self.jobs = {job["job_id"]: job for job in jobs}
        ready = [n for n in nodes if n["status"] == "online" and n["approval"] == "approved"]
        pending = sum(n["approval"] == "pending" for n in nodes)
        busy = sum(job["status"] == "running" for job in jobs)
        queued = sum(job["status"] in ("queued", "scheduled") for job in jobs)
        idle = sum(bool(n["accepting_jobs"]) for n in ready)
        summary = (f"{len(ready)} machines online ({idle} idle)  ·  {busy} running  ·  {queued} waiting"
                   + (f"  ·  [b yellow]{pending} awaiting approval[/]" if pending else ""))
        self.query_one("#summary", Static).update(Text.from_markup(summary))

        node_rows = []
        for node in sorted(nodes, key=lambda n: ({"pending": 0, "approved": 1}.get(n["approval"], 2), n["hostname"])):
            if node["current_job_ids"]:
                sharing = f"running {len(node['current_job_ids'])} job(s)"
            else:
                sharing = "ready" if node["accepting_jobs"] else (node["availability_reason"] or "—")
            node_rows.append((node["node_id"], node["hostname"], styled(node["approval"]), styled(node["status"]),
                              sharing[:40], node.get("container_runtime") or "—", str(node["cpu_logical_cores"]),
                              gib(node["total_ram_bytes"]), f"{node['cpu_utilization_percent']:.0f}"))
        self._fill("#nodes", node_rows)
        job_rows = []
        for job in jobs:
            outcome = job.get("error") or ("" if job.get("exit_code") is None else f"exit {job['exit_code']}")
            if not outcome and job.get("waiting_reason"):
                outcome = Text(job["waiting_reason"][:70], style="yellow")
            else:
                outcome = outcome[:70]
            job_rows.append((job["job_id"], job["job_id"][:8], job["name"][:32], styled(job["status"]),
                             job.get("node_hostname") or "—", str(job["attempts"]), outcome))
        self._fill("#jobs", job_rows)
        self._fill("#audit-table", [(str(i), row["at"][:19].replace("T", " "), row["actor"], row["action"],
                                     (row["target"] or "")[:8], row["detail"] or "") for i, row in enumerate(audit)])
        if log is not None and self.log_job:
            log_job, log_offset, (data, _size, _status) = log
            if log_job != self.log_job or log_offset != self.log_offset:
                data = b""  # a stale answer for a job (or position) no longer shown: drop it
            if data:
                self.log_offset += len(data)
                text = self._log_partial + data.decode("utf-8", errors="replace")
                lines = text.split("\n")
                self._log_partial = lines.pop()
                widget = self.query_one("#log", RichLog)
                for line in lines:
                    widget.write(line)

    def _fill(self, selector: str, rows: list[tuple]) -> None:
        """Update a table without moving the selection: rebuilding it would make the cursor jump through
        other rows (and switch the log pane to them)."""
        table = self.query_one(selector, DataTable)
        keys = [str(row[0]) for row in rows]
        if [key.value for key in table.rows] == keys:
            columns = list(table.columns)
            for key, *cells in rows:
                for column, value in zip(columns, cells, strict=True):
                    table.update_cell(str(key), column, value)
            return
        selected = self._selected_key(table)
        with self.prevent(DataTable.RowHighlighted), table.prevent(DataTable.RowHighlighted):
            table.clear()
            for key, *cells in rows:
                table.add_row(*cells, key=str(key))
            if selected in keys:
                table.move_cursor(row=keys.index(selected), animate=False)

    @staticmethod
    def _selected_key(table: DataTable) -> str | None:
        if table.row_count == 0:
            return None
        try:
            return table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value
        except Exception:  # noqa: BLE001
            return None

    @on(DataTable.RowHighlighted, "#jobs")
    def job_selected(self, event: DataTable.RowHighlighted) -> None:
        key = event.row_key.value
        if key and key != self.log_job:
            self.log_job, self.log_offset, self._log_partial = key, 0, ""
            log = self.query_one("#log", RichLog)
            log.clear()
            job = self.jobs.get(key, {})
            log.write(Text(f"{job.get('name', key)} · {job.get('status', '')}", style="bold"))
            if job.get("waiting_reason"):
                log.write(Text(f"Waiting: {job['waiting_reason']}", style="yellow"))
            self.fetch()

    # ------------------------------------------------------------ actions
    TAB_TABLES: ClassVar = {"machines": "#nodes", "jobs-tab": "#jobs", "audit": "#audit-table"}

    def action_tab(self, tab: str) -> None:
        self.query_one(TabbedContent).active = "jobs-tab" if tab == "jobs" else tab

    @on(TabbedContent.TabActivated)
    def tab_activated(self, event: TabbedContent.TabActivated) -> None:
        # Put the keyboard in the visible table (not the tab strip), so arrows and actions work at once.
        if selector := self.TAB_TABLES.get(event.pane.id or ""):
            self.query_one(selector, DataTable).focus()

    def _selected_node(self) -> dict | None:
        key = self._selected_key(self.query_one("#nodes", DataTable))
        return self.nodes.get(key) if key else None

    def _selected_job(self) -> dict | None:
        key = self._selected_key(self.query_one("#jobs", DataTable))
        return self.jobs.get(key) if key else None

    def action_approve(self) -> None:
        node = self._selected_node()
        if node is None or node["approval"] != "pending":
            self.notify("Select a pending machine on the Machines tab", severity="warning")
            return

        def done(code: str | None) -> None:
            if code is None:
                return
            if code.strip():
                # The coordinator checks the code; the dashboard never knows it.
                self.perform(lambda: self.client.approve(node["node_id"], code), f"Approved {node['hostname']}")

        self.push_screen(PromptScreen(f"Ask the owner of {node['hostname']} to read you the pairing code on "
                                      "their screen, and type it here:", "XXXX-XXXX"), done)

    def action_revoke(self) -> None:
        node = self._selected_node()
        if node is None or node["approval"] == "revoked":
            self.notify("Select a pending or approved machine on the Machines tab", severity="warning")
            return
        self.push_screen(PromptScreen(f"Revoke {node['hostname']}? Its credential stops working immediately.",
                                      confirm_only=True),
                         lambda ok: ok and self.perform(lambda: self.client.revoke(node["node_id"]),
                                                           f"Revoked {node['hostname']}"))

    def action_cancel_job(self) -> None:
        job = self._selected_job()
        if job is None or job["status"] in FINISHED:
            self.notify("Select a queued or running job on the Jobs tab", severity="warning")
            return
        self.push_screen(PromptScreen(f"Cancel {job['name']}?", confirm_only=True),
                         lambda ok: ok and self.perform(lambda: self.client.cancel(job["job_id"]),
                                                           f"Cancelled {job['name']}"))

    def action_download(self) -> None:
        job = self._selected_job()
        if job is None or not job.get("output_sha256"):
            self.notify("Select a job that produced outputs on the Jobs tab", severity="warning")
            return
        dest = Path("mesh-results") / f"{job['name']}-{job['job_id'][:8]}"
        self.perform(lambda: self.client.download_output(job["job_id"], dest), f"Outputs saved to {dest}")

    @work(thread=True)
    def perform(self, call, success: str) -> None:
        try:
            call()
        except MeshError as exc:
            self.call_from_thread(self.notify, str(exc), severity="error")
            return
        self.call_from_thread(self.notify, success)
        self.call_from_thread(self.action_refresh)
