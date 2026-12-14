"""Compatibility launcher for the BriefReady Streamlit application."""

import runpy

runpy.run_module("briefready.ui.app", run_name="__main__")
