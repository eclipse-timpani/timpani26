# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Text lookup for the explain page: one catalogue per language
(explain_text_en.py, explain_text_ko.py, plus the TT texts of
explain_text_tt_en.py and explain_text_tt_ko.py), filled with str.format.
"""

from types import MappingProxyType
from typing import Any, Mapping

import explain_text_en
import explain_text_ko
import explain_text_tt_en
import explain_text_tt_ko

DEFAULT_LANG = "en"
CATALOGUES: Mapping[str, Mapping[str, str]] = MappingProxyType({
    "en": MappingProxyType({**explain_text_en.TEXT,
                            **explain_text_tt_en.TEXT}),
    "ko": MappingProxyType({**explain_text_ko.TEXT,
                            **explain_text_tt_ko.TEXT}),
})
LANGS = tuple(CATALOGUES)


def text(lang: str, key: str, **values: Any) -> str:
    """The text for key in lang; raises KeyError for an unknown one."""
    return CATALOGUES[lang][key].format(**values)
