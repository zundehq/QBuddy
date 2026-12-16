"""QBuddy in JupyterLab: the server part, which starts `qbuddy watch` for each project a notebook or file of it is
open from, and passes its events to JupyterLab's pages; and the page's part, built into labextension/."""

__version__ = "0.1.0"


def _jupyter_labextension_paths():
    return [{"src": "labextension", "dest": "qbuddy-jupyterlab"}]


def _jupyter_server_extension_points():
    return [{"module": "qbuddy_jupyterlab"}]


def _load_jupyter_server_extension(serverapp):
    from .handlers import setup

    setup(serverapp)
