"""The Jupyter server's addresses for QBuddy's JupyterLab extension, under /qbuddy/. Each needs the server's own
login, as every address of Jupyter's does: a page of JupyterLab's reaches them, and nothing else.

- POST watch   {path, hardware, telemetry, again}: the watch of the project PATH is in, started if need be
- GET  events  ?project=&after=: the watch's events from AFTER, waiting up to WAIT_S for one
- POST say     {project, said}: one of the developer's answers, to the watch
- GET  history ?project=: every job of the project, and its accuracy
- GET  goal    ?project=: what the goal form shows: qbuddy.toml as written, its problems, the program files
- POST goal    {project, changes, digest}: the form's changes, written by `qbuddy goal --set`, or why not
- POST limit   {dollars}: the daily limit on cards; every watch starts again with it
- POST stop    {project}: stops one watch, or every one with no project
- GET  doctor: what `qbuddy doctor --json` says of the machine, whether the tour is copied, and the sandbox's build
- POST build: starts `qbuddy image build`, unless it is under way; GET build: how it goes, and its last lines
- POST tour: QBuddy's tour, copied into the folder the server serves unless it is there; the lesson to open
"""

import asyncio
import json

import tornado
from jupyter_server.base.handlers import APIHandler
from jupyter_server.utils import url_path_join

from .machine import Machine, TourError
from .watches import IDLE_S, Watches, WatchError

WAIT_S = 20


class Base(APIHandler):
    def initialize(self, watches, machine):
        self.watches = watches
        self.machine = machine

    def body(self):
        try:
            said = json.loads(self.request.body or b"{}")
        except ValueError:
            raise tornado.web.HTTPError(400, "not JSON") from None
        if not isinstance(said, dict):
            raise tornado.web.HTTPError(400, "not a JSON object")
        return said

    def reply(self, status, said):
        self.set_status(status)
        self.set_header("Content-Type", "application/json")
        self.finish(json.dumps(said))

    async def off_the_loop(self, work, *args):
        return await asyncio.get_running_loop().run_in_executor(None, work, *args)


class WatchHandler(Base):
    @tornado.web.authenticated
    async def post(self):
        said = self.body()
        try:
            found = await self.off_the_loop(self.watches.ensure, said.get("path"), said.get("hardware") is True,
                                            said.get("telemetry") is not False, said.get("again") is True)
        except WatchError as error:
            return self.reply(400, {"why": str(error)})
        if found is None:
            return self.reply(404, {"why": "no qbuddy.toml in its folder or above it"})
        self.reply(200, {k: v for k, v in found.items() if k != "events"})


class EventsHandler(Base):
    @tornado.web.authenticated
    async def get(self):
        watch = self.watches.get(self.get_argument("project", ""))
        if watch is None:
            return self.reply(404, {"why": "QBuddy is not watching that project"})
        try:
            after = max(int(self.get_argument("after", "0")), 0)
        except ValueError:
            return self.reply(400, {"why": "after is a whole number"})
        await watch.wait(after, WAIT_S)
        self.reply(200, watch.since(after))


class SayHandler(Base):
    @tornado.web.authenticated
    def post(self):
        said = self.body()
        try:
            sent = self.watches.say(said.get("project"), said.get("said"))
        except WatchError as error:
            return self.reply(400, {"why": str(error)})
        self.reply(200 if sent else 409, {"sent": sent} if sent else {"sent": False,
                                                                       "why": "QBuddy is not watching that project now"})


class HistoryHandler(Base):
    @tornado.web.authenticated
    async def get(self):
        try:
            found = await self.off_the_loop(self.watches.history, self.get_argument("project", ""))
        except WatchError as error:
            return self.reply(404, {"why": str(error)})
        self.reply(200, found)


class GoalHandler(Base):
    @tornado.web.authenticated
    async def get(self):
        try:
            found = await self.off_the_loop(self.watches.goal, self.get_argument("project", ""))
        except WatchError as error:
            return self.reply(404, {"why": str(error)})
        self.reply(200, found)

    @tornado.web.authenticated
    async def post(self):
        said = self.body()
        try:
            written, answered = await self.off_the_loop(self.watches.set_goal, said.get("project"), said.get("changes"),
                                                        said.get("digest"))
        except WatchError as error:
            return self.reply(400, {"why": str(error)})
        self.reply(200 if written else 409, answered)


class LimitHandler(Base):
    @tornado.web.authenticated
    async def post(self):
        said = self.body()
        try:
            answered = await self.off_the_loop(self.watches.set_limit, said.get("dollars"))
        except WatchError as error:
            return self.reply(400, {"why": str(error)})
        self.reply(200, answered)


class StopHandler(Base):
    @tornado.web.authenticated
    def post(self):
        said = self.body()
        project = said.get("project")
        if project is None:
            self.watches.stop_all()
        else:
            self.watches.stop(project)
        self.reply(200, {"stopping": True})


class DoctorHandler(Base):
    @tornado.web.authenticated
    async def get(self):
        self.reply(200, await self.off_the_loop(self.machine.doctor))


class BuildHandler(Base):
    @tornado.web.authenticated
    def get(self):
        self.reply(200, self.machine.build.now())

    @tornado.web.authenticated
    async def post(self):
        self.reply(200, await self.off_the_loop(self.machine.start_build))


class TourHandler(Base):
    @tornado.web.authenticated
    async def post(self):
        try:
            found = await self.off_the_loop(self.machine.tour)
        except (TourError, OSError) as error:
            return self.reply(400, {"why": str(error)})
        self.reply(200, found)


def setup(serverapp):
    """Adds QBuddy's addresses to the server, stops a watch no page has asked about for IDLE_S, and stops every watch
    when the server stops."""
    import atexit

    chosen = serverapp.config.get("QBuddy", {}).get("command")
    watches = Watches(serverapp.root_dir, command=chosen if isinstance(chosen, str) and chosen else None)
    machine = Machine(serverapp.root_dir, watches.command)
    base = serverapp.web_app.settings["base_url"]
    routes = [("watch", WatchHandler), ("events", EventsHandler), ("say", SayHandler), ("history", HistoryHandler),
              ("goal", GoalHandler), ("limit", LimitHandler), ("stop", StopHandler), ("doctor", DoctorHandler),
              ("build", BuildHandler), ("tour", TourHandler)]
    serverapp.web_app.add_handlers(".*$", [(url_path_join(base, "qbuddy", name), handler,
                                            {"watches": watches, "machine": machine}) for name, handler in routes])
    tornado.ioloop.PeriodicCallback(watches.stop_idle, 60_000).start()
    atexit.register(watches.stop_all, "stopped", "the Jupyter server stopped", True)
    serverapp.log.info("QBuddy: watches start as notebooks and files in a folder with qbuddy.toml are opened; "
                       "one no page has asked about for %d minutes is stopped", IDLE_S // 60)
    return watches
