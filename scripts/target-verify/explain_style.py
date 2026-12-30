# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
The inline style sheet of the explain page (explain_view.py): colour
tokens for light and dark mode, the page layout, and the classes of the
SVG picture (budget picture, Job lane, marker lanes, TT lane, hold band,
TT markers) and of the legend swatches. No external resource.
"""

STYLE = """
:root{--bg:#fff;--fg:#1b1b1b;--muted:#555;--line:#ccc;--plot:#fafafa;
--budget:#1f5fbf;--thr:#f0a030;--run:#6b8e23;--win:#888;--dl:#333;
--post:#1f7a4d;--act:#0e7490;--promote:#6a3fb5;--norefill:#999;
--miss:#c62828;--mit:#c2185b;--exceed:#b45309;--jobq:#9db7e0;
--jobrun:#1f5fbf;--bannerbg:#fff1c2;--bannerfg:#5a3d00;--tt:#7b2d8e;
--ttslot:#7b2d8e;--holds:#7b2d8e;--kick:#0f766e}
@media (prefers-color-scheme:dark){:root{--bg:#161616;--fg:#e8e8e8;
--muted:#aaa;--line:#444;--plot:#1f1f1f;--budget:#6fa8ff;--win:#999;
--dl:#ddd;--post:#4cc38a;--act:#38bdf8;--promote:#b39bff;--norefill:#888;
--miss:#ff6b6b;--mit:#ff7ac6;--exceed:#f59e0b;--jobq:#33507a;
--jobrun:#6fa8ff;--bannerbg:#4a3a00;--bannerfg:#ffe9a8;--tt:#d79cf0;
--ttslot:#d79cf0;--holds:#d79cf0;--kick:#2dd4bf}}
body{margin:0 auto;max-width:1100px;padding:16px;background:var(--bg);
color:var(--fg);font:15px/1.5 system-ui,sans-serif}
.banner{background:var(--bannerbg);color:var(--bannerfg);
border:3px solid currentColor;padding:12px 16px;font-size:26px;
font-weight:700;text-align:center;letter-spacing:.02em}
h2{margin-top:32px;border-bottom:1px solid var(--line)}
dl.statements dt{font-weight:700;margin-top:10px}
dl.statements dd{margin:2px 0 0 0}
table{border-collapse:collapse;width:100%;font-size:14px}
table.steps{font-size:13px}
th,td{border-bottom:1px solid var(--line);padding:4px 6px;
text-align:left;vertical-align:top}
td.num{text-align:right;font-variant-numeric:tabular-nums}
td.nowrap{white-space:nowrap}
td.nowrap code,td.flags code{overflow-wrap:normal}
code,.mono{font-family:ui-monospace,monospace;font-size:12px;
overflow-wrap:anywhere}
tr.miss td,tr.late td,tr.ttmiss td{color:var(--miss);font-weight:600}
tr.tool td{font-style:italic}
.muted{color:var(--muted)}
.wrap{overflow-x:auto}
svg{width:100%;height:auto;display:block;min-width:600px}
svg .plot{fill:var(--plot);stroke:var(--line)}
svg .budget{fill:none;stroke:var(--budget);stroke-width:2.5}
svg .throttled{fill:var(--thr);fill-opacity:.25}
svg .running{fill:var(--run)}
svg .window{stroke:var(--win);stroke-dasharray:2 3}
svg .guide{stroke:var(--line);stroke-dasharray:1 3}
svg .tick{stroke:var(--muted)}
svg .lbl{fill:var(--fg);font-size:11px}
svg .jobq{fill:var(--jobq)}
svg .jobrun{fill:var(--jobrun)}
svg .jobdl{stroke:var(--dl);stroke-width:2}
svg .joblate{fill:var(--miss);fill-opacity:.55}
svg .mk-post{fill:var(--post)}
svg .mk-activate{fill:var(--act)}
svg .mk-promote{fill:var(--promote)}
svg .mk-norefill{fill:none;stroke:var(--norefill);stroke-width:2}
svg .mk-budgetexceed{fill:var(--exceed)}
svg .mk-miss{fill:var(--miss);stroke:var(--bg);stroke-width:1}
svg .mk-mit{fill:var(--mit);stroke:var(--fg);stroke-width:1}
svg .ttslot{fill:none;stroke:var(--ttslot);stroke-width:1.5;
stroke-dasharray:4 2}
svg .ttrun{fill:var(--tt)}
svg .ttrel{stroke:var(--tt);stroke-width:2}
svg .ttdl{stroke:var(--dl);stroke-width:2;stroke-dasharray:3 2}
svg .ttlate{fill:var(--miss);fill-opacity:.55}
svg .ttholds{fill:var(--holds);fill-opacity:.12}
svg .mk-ttpreempt{fill:var(--tt)}
svg .mk-kick{fill:var(--kick)}
svg .mk-nokick{fill:none;stroke:var(--kick);stroke-width:2}
svg .mk-ttoverrun{fill:none;stroke:var(--tt);stroke-width:2;
stroke-dasharray:2 2}
svg .mk-ttdmiss{fill:var(--miss)}
svg .mk-ttreport{fill:var(--exceed);stroke:var(--fg);stroke-width:1}
p.note{margin:4px 0 8px 0;font-size:13px}
details.more{margin-top:12px}
details.more summary{cursor:pointer;font-weight:700}
p.summary{margin:8px 0}
.legend span{display:inline-block;margin:0 14px 4px 0}
.sw{display:inline-block;width:14px;height:10px;margin-right:4px;
vertical-align:middle}
.sw.budget{background:var(--budget)}.sw.throttled{background:var(--thr)}
.sw.running{background:var(--run)}.sw.window{border-left:2px dotted var(--win)}
.sw.jobq{background:var(--jobq)}.sw.jobrun{background:var(--jobrun)}
.sw.jobdl{border-left:2px solid var(--dl)}
.sw.late{background:var(--miss);opacity:.55}
.sw.post{background:var(--post);border-radius:50%}
.sw.activate{background:var(--act);border-radius:50%}
.sw.promote{background:var(--promote);border-radius:50%}
.sw.norefill{border:2px solid var(--norefill);border-radius:50%}
.sw.exceed{background:var(--exceed);border-radius:50%}
.sw.miss{background:var(--miss);border-radius:50%}
.sw.mit{background:var(--mit);width:9px;height:9px;margin:0 6px 0 2px;
transform:rotate(45deg)}
.sw.ttslot{border:1.5px dashed var(--ttslot)}.sw.ttrun{background:var(--tt)}
.sw.ttrel{border-left:2px solid var(--tt)}
.sw.ttdl{border-left:2px dashed var(--dl)}
.sw.ttlate{background:var(--miss);opacity:.55}
.sw.ttholds{background:var(--holds);opacity:.25}
.sw.ttpreempt{background:var(--tt);border-radius:50%}
.sw.kick{background:var(--kick);border-radius:50%}
.sw.nokick{border:2px solid var(--kick);border-radius:50%}
.sw.ttoverrun{border:2px dashed var(--tt);border-radius:50%}
.sw.ttdmiss{background:var(--miss);border-radius:50%}
.sw.ttreport{background:var(--exceed);border-radius:50%}
"""
