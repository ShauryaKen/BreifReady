import json
import os
import re
import time
import traceback
from datetime import datetime
from typing import Literal, Optional

import streamlit as st
from google import genai
from google.genai import types
from pydantic import BaseModel, Field

st.set_page_config(
    page_title="BriefReady — AI Scope & Brief Auditor",
    page_icon="📋",
    layout="wide",
)

st.markdown(
    """<style>
.sec-confirmed {
    border-left: 5px solid #22c55e;
    background: rgba(34, 197, 94, 0.14);
    padding: 10px 14px;
    border-radius: 6px;
    margin-bottom: 10px;
}
.sec-unclear {
    border-left: 5px solid #f59e0b;
    background: rgba(245, 158, 11, 0.14);
    padding: 10px 14px;
    border-radius: 6px;
    margin-bottom: 10px;
}
.sec-missing {
    border-left: 5px solid #ef4444;
    background: rgba(239, 68, 68, 0.14);
    padding: 10px 14px;
    border-radius: 6px;
    margin-bottom: 10px;
}
.card-confirmed {
    border-left: 4px solid #22c55e;
    background: rgba(34, 197, 94, 0.08);
    padding: 12px 14px;
    border-radius: 6px;
    margin-bottom: 8px;
}
.card-unclear {
    border-left: 4px solid #f59e0b;
    background: rgba(245, 158, 11, 0.08);
    padding: 12px 14px;
    border-radius: 6px;
    margin-bottom: 8px;
}
.card-missing {
    border-left: 4px solid #ef4444;
    background: rgba(239, 68, 68, 0.08);
    padding: 12px 14px;
    border-radius: 6px;
    margin-bottom: 8px;
}
.badge-confirmed { color: #16a34a; font-weight: 700; font-size: 0.95rem; }
.badge-unclear   { color: #d97706; font-weight: 700; font-size: 0.95rem; }
.badge-missing   { color: #dc2626; font-weight: 700; font-size: 0.95rem; }
.quote-text      { font-style: italic; opacity: 0.92; margin: 6px 0; }
.meta-line       { margin-top: 6px; font-size: 0.92rem; }
.thread-ts       { text-align: right; font-size: 0.78rem; opacity: 0.68; margin-bottom: 4px; }
</style>""",
    unsafe_allow_html=True,
)
