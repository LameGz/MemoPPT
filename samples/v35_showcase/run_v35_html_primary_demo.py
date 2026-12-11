#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""1:1 Full-Resolution Blind-Test Showcase for the Primary `--engine html` Pipeline (v3.6 P2-P4).

Uses the EXACT same corporate templates, facts.json, and grounded library assets as the
earlier v3.5 template showcase, but authors bespoke visual-first HTML+SVG slides compiled via:
  hermes_ppt.py prepare (emits tokens.css)
    -> hermes_ppt.py resolve (verified library_db asset binding)
    -> hermes_ppt.py build --engine html
         -> html_fact_inject.py (data-fact + chart fact refs + fact_lock.json)
         -> visual_critic.py (zero inner-box voids, zero detached labels, >=65% active ink grid)
         -> ppt_gate.py (8-stage deterministic Track B2 PPTX export, native_char_ratio=1.0)

Produces 3 full-size 1280x720 1:1 reference PNGs + 3 editable Track B2 .pptx decks under
`samples/v35_showcase/html_primary/` for direct 1:1 visual inspection.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
KIT_ROOT = HERE.parent.parent
TOOLS = KIT_ROOT / "tools"
OUT_DIR = HERE / "html_primary"

sys.path.insert(0, str(HERE))
from run_v35_showcase import build_corporate_templates, build_demo_visual_assets  # noqa: E402


def run_tool(script: str, *args: str) -> tuple[int, dict[str, Any]]:
    res = subprocess.run(
        [sys.executable, str(TOOLS / script), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    if not res.stdout.strip():
        raise RuntimeError(f"{script} empty stdout; rc={res.returncode}; stderr={res.stderr}")
    return res.returncode, json.loads(res.stdout)


SLIDE_01_EXEC_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<link rel="stylesheet" href="tokens.css" />
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  html, body {
    width: 1280px; height: 720px; overflow: hidden;
    background: var(--ppt-bg); color: var(--ppt-text);
    font-family: var(--ppt-font-minor);
  }
  .slide { position: relative; width: 1280px; height: 720px; }
  .header-band {
    position: absolute; top: 0; left: 0; width: 1280px; height: 112px;
    background: linear-gradient(92deg, #0F2744 0%, #1E3A8A 100%);
  }
  .eyebrow {
    position: absolute; left: 56px; top: 20px;
    font-size: 12px; font-weight: 700; letter-spacing: 2.2px;
    color: #93C5FD; text-transform: uppercase;
  }
  .headline {
    position: absolute; left: 56px; top: 46px; width: 1168px;
    font-family: var(--ppt-font-major); font-size: 29px; font-weight: 700;
    color: #FFFFFF; line-height: 1.22;
  }
  .kpi-ribbon {
    position: absolute; left: 56px; top: 132px; width: 1168px; height: 112px;
    background: #FFFFFF; border: 1px solid #CBD5E1; border-top: 4px solid #1D4ED8;
    border-radius: 10px; box-shadow: 0 4px 14px rgba(15,23,42,0.06);
    display: grid; grid-template-columns: repeat(4, 1fr);
    padding: 14px 4px;
  }
  .kc {
    padding: 2px 22px; border-right: 1px solid #E2E8F0;
    display: flex; flex-direction: column; justify-content: center; gap: 4px;
  }
  .kc:last-child { border-right: none; }
  .kl { font-size: 13px; color: #64748B; font-weight: 700; }
  .kv { line-height: 1.05; font-size: 38px; color: #1D4ED8; font-weight: 700; }
  .kv .fact-num { font-size: 38px; color: #1D4ED8; font-weight: 700; }
  .kv .fact-unit { font-size: 17px; color: #475569; font-weight: 700; margin-left: 3px; }
  .kc.alert .kv, .kc.alert .kv .fact-num { color: #B45309; }
  .kd { font-size: 12px; color: #059669; font-weight: 700; }
  .kc.alert .kd { color: #B45309; }

  .sec-row {
    position: absolute; left: 56px; top: 266px; width: 1168px;
    display: flex; align-items: baseline; gap: 14px;
  }
  .sec-title { font-size: 18px; font-weight: 700; color: #0F172A; }
  .sec-note { font-size: 13px; color: #64748B; }

  table.ledger {
    position: absolute; left: 56px; top: 300px; width: 1168px;
    border-collapse: collapse; font-size: 14px;
  }
  table.ledger th {
    background: #0F2744; color: #FFFFFF; font-weight: 700;
    text-align: left; padding: 11px 14px;
  }
  table.ledger td {
    background: #FFFFFF; color: #1E293B; padding: 11px 14px;
    border-bottom: 1px solid #E2E8F0; line-height: 1.35;
  }
  table.ledger tr:nth-child(even) td { background: #F1F5F9; }
  .mono { font-weight: 700; color: #1D4ED8; }

  .decision-bar {
    position: absolute; left: 56px; top: 582px; width: 1168px; height: 68px;
    background: #EFF6FF; border: 1px solid #BFDBFE; border-left: 5px solid #1D4ED8;
    border-radius: 8px; padding: 14px 22px;
    display: flex; align-items: center;
  }
  .decision-txt { font-size: 15px; font-weight: 700; color: #1E3A8A; line-height: 1.38; }

  .footer-l { position: absolute; left: 56px; top: 672px; font-size: 12px; color: #64748B; }
  .footer-r { position: absolute; right: 56px; top: 672px; font-size: 12px; color: #64748B; }
</style>
</head>
<body>
<div class="slide" data-ppt-slide="1">
  <div class="header-band" data-ppt="bake"></div>
  <div class="eyebrow" data-ppt-role="eyebrow">01 · Q3 EXECUTIVE SCORECARD · ATLAS SEMICONDUCTOR</div>
  <h1 class="headline" data-ppt-role="title">营收与封装良率双达预期，下季聚焦 B 线基板翘曲收口与产能复制</h1>

  <div class="kpi-ribbon" data-ppt="card" data-ppt-name="kpi-ribbon">
    <div class="kc">
      <div class="kl" data-ppt-role="label">单季营业收入</div>
      <div class="kv" data-ppt-role="kpi" data-fact="F1" data-fact-mode="split"></div>
      <div class="kd" data-ppt-role="label">同比增速 +26.8% ▲</div>
    </div>
    <div class="kc">
      <div class="kl" data-ppt-role="label">综合封装良率</div>
      <div class="kv" data-ppt-role="kpi" data-fact="F2" data-fact-mode="split"></div>
      <div class="kd" data-ppt-role="label">在线 AOI 审核放行 ✓</div>
    </div>
    <div class="kc">
      <div class="kl" data-ppt-role="label">核心大客准交率</div>
      <div class="kv" data-ppt-role="kpi" data-fact="F3" data-fact-mode="split"></div>
      <div class="kd" data-ppt-role="label">重点订单全部按期签收</div>
    </div>
    <div class="kc alert">
      <div class="kl" data-ppt-role="label">经营现金净额</div>
      <div class="kv" data-ppt-role="kpi" data-fact="F4" data-fact-mode="split"></div>
      <div class="kd" data-ppt-role="label">回款周期继续压降中</div>
    </div>
  </div>

  <div class="sec-row">
    <div class="sec-title" data-ppt-role="subtitle">主力封装产线季度良率与卡点诊断台账</div>
    <div class="sec-note" data-ppt-role="label">（数据锁定自 MES 季度台账 · 责任人已到岗）</div>
  </div>

  <table class="ledger" data-ppt-name="line-ledger">
    <thead>
      <tr>
        <th style="width:205px;">主力产线</th>
        <th style="width:105px;">季度良率</th>
        <th style="width:105px;">检测节拍</th>
        <th style="width:395px;">现场瓶颈与根因诊断</th>
        <th style="width:358px;">下季纠偏与复制动作</th>
      </tr>
    </thead>
    <tbody>
      <tr>
        <td><b>LINE-A · 晶圆级封装</b></td>
        <td class="mono" data-fact="F2"></td>
        <td data-fact="F8"></td>
        <td>在线双相机 AOI 标定冻结，缺陷误报压至极低</td>
        <td>打包工艺参数包，本月内横向复制到扩产工位</td>
      </tr>
      <tr>
        <td><b>LINE-B · 高密倒装线</b></td>
        <td class="mono" data-fact="F9"></td>
        <td>需压缩</td>
        <td>新基板批次存在微翘曲，引发人工复判排队</td>
        <td>联合供应商锁死烘烤曲线，增加来料平整度全检</td>
      </tr>
      <tr>
        <td><b>LINE-C · 车规专线</b></td>
        <td class="mono" data-fact="F10"></td>
        <td>满载稳定</td>
        <td>车规良率稳居厂区标杆，高峰期排产趋近饱和</td>
        <td>按高毛利订单优先排程，预留预防性维护窗口</td>
      </tr>
      <tr>
        <td><b>厂区综合质量基准</b></td>
        <td class="mono" data-fact="F12"></td>
        <td>全量追溯</td>
        <td>毛利率随高阶封装占比抬升，单位损耗收敛</td>
        <td>推行双周良率复盘会，异常批次当日定位闭环</td>
      </tr>
    </tbody>
  </table>

  <div class="decision-bar" data-ppt="card" data-ppt-name="decision-bar">
    <div class="decision-txt" data-ppt-role="banner">管理决议：优先把 LINE-A 已验证的光学标定作业包复制到 LINE-B，两周内消除基板复判排队并锁定高毛利扩产排程。</div>
  </div>

  <div class="footer-l" data-ppt-role="footer">数据来源：财务部与 MES 季度核对台账 · 全部数字由 data-fact 注入并过 fact_lock</div>
  <div class="footer-r" data-ppt-role="footer">01 / 03</div>
</div>
</body>
</html>
"""

SLIDE_02_BP_HYBRID_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<link rel="stylesheet" href="tokens.css" />
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  html, body {
    width: 1280px; height: 720px; overflow: hidden;
    background: #0B1120; color: #F8FAFC;
    font-family: var(--ppt-font-minor);
  }
  .slide {
    position: relative; width: 1280px; height: 720px;
    background: radial-gradient(circle at 82% 16%, rgba(56,189,248,0.14), transparent 44%), #0B1120;
  }
  .left-rail { position: absolute; left: 0; top: 0; width: 8px; height: 720px; background: #38BDF8; }
  .eyebrow {
    position: absolute; left: 52px; top: 28px;
    font-size: 12px; font-weight: 700; letter-spacing: 2.2px; color: #38BDF8; text-transform: uppercase;
  }
  .headline {
    position: absolute; left: 52px; top: 52px; width: 1176px;
    font-family: var(--ppt-font-major); font-size: 29px; font-weight: 700; color: #F8FAFC;
  }
  .divider { position: absolute; left: 52px; top: 98px; width: 1176px; height: 1px; background: #1E293B; }

  /* Left 58%: Hybrid Editable Architecture Diagram (text-free SVG connectors + native HTML div nodes!) */
  .diag-zone { position: absolute; left: 52px; top: 118px; width: 690px; height: 446px; }
  .diag-svg { position: absolute; left: 0; top: 0; width: 690px; height: 446px; }
  .d-kicker {
    position: absolute; left: 16px; top: 12px;
    font-size: 13px; font-weight: 700; color: #38BDF8; letter-spacing: 1px;
  }
  .node {
    position: absolute; padding: 14px 16px;
    display: flex; flex-direction: column; gap: 5px;
  }
  .nt { font-size: 15px; font-weight: 700; color: #F8FAFC; }
  .nb { font-size: 13px; color: #94A3B8; line-height: 1.42; }
  .nv { font-size: 18px; font-weight: 700; color: #38BDF8; }

  /* Right 42%: Grounded Hardware Photo + Tight Spec Strip */
  .photo-wrap {
    position: absolute; left: 766px; top: 118px; width: 462px; height: 316px;
    border-radius: 12px; overflow: hidden; border: 1px solid #334155;
  }
  .photo-wrap img { width: 462px; height: 316px; object-fit: cover; display: block; }
  .spec-strip {
    position: absolute; left: 766px; top: 450px; width: 462px; height: 114px;
    background: #111C32; border: 1px solid #1E3A5F; border-top: 3px solid #38BDF8;
    border-radius: 10px; display: grid; grid-template-columns: repeat(3, 1fr); padding: 14px 6px;
  }
  .sp { padding: 0 12px; border-right: 1px solid #1E293B; display: flex; flex-direction: column; justify-content: center; gap: 4px; }
  .sp:last-child { border-right: none; }
  .sp-l { font-size: 12px; color: #94A3B8; font-weight: 700; }
  .sp-v { font-size: 28px; font-weight: 700; color: #38BDF8; line-height: 1.08; }
  .sp-v .fact-num { font-size: 28px; font-weight: 700; color: #38BDF8; }
  .sp-v .fact-unit { font-size: 13px; font-weight: 700; color: #CBD5E1; margin-left: 2px; }
  .sp-s { font-size: 11px; color: #64748B; }

  .bottom-bar {
    position: absolute; left: 52px; top: 584px; width: 1176px; height: 64px;
    background: #13223A; border: 1px solid #1E3A5F; border-left: 5px solid #38BDF8;
    border-radius: 8px; padding: 14px 20px; display: flex; align-items: center;
  }
  .bottom-txt { font-size: 15px; font-weight: 700; color: #E0F2FE; }
  .footer-l { position: absolute; left: 52px; top: 672px; font-size: 12px; color: #64748B; }
  .footer-r { position: absolute; right: 52px; top: 672px; font-size: 12px; color: #64748B; }
</style>
</head>
<body>
<div class="slide" data-ppt-slide="2">
  <div class="left-rail" data-ppt="bake"></div>
  <div class="eyebrow" data-ppt-role="eyebrow">02 · NEBULA-X3 HARDWARE &amp; HYBRID ARCHITECTURE · SERIES A BP</div>
  <h1 class="headline" data-ppt-role="title">Nebula-X3 以低功耗片上大带宽架构直替存量工控卡，端到端推理延迟稳压毫秒级</h1>
  <div class="divider" data-ppt="bake"></div>

  <!-- Hybrid Diagram: Text-free SVG connectors behind native editable HTML node divs -->
  <div class="diag-zone">
    <div class="diag-svg" data-ppt="diagram" data-ppt-name="arch-connectors">
      <svg viewBox="0 0 690 446" width="690" height="446" xmlns="http://www.w3.org/2000/svg">
        <defs>
          <marker id="cyanArr" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto">
            <path d="M 0 1 L 10 5 L 0 9 z" fill="#38BDF8"/>
          </marker>
          <marker id="mintArr" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto">
            <path d="M 0 1 L 10 5 L 0 9 z" fill="#2DD4BF"/>
          </marker>
        </defs>
        <rect x="2" y="2" width="686" height="442" rx="12" fill="rgba(17,28,50,0.55)" stroke="#1E3A5F" stroke-width="1.5"/>
        <!-- Architectural node frames in pure vector layer (zero <text>!) -->
        <rect x="18" y="48" width="196" height="146" rx="10" fill="#111C32" stroke="#334155" stroke-width="1.2"/>
        <rect x="258" y="48" width="194" height="146" rx="10" fill="#132544" stroke="#38BDF8" stroke-width="1.8"/>
        <rect x="496" y="48" width="176" height="146" rx="10" fill="#111C32" stroke="#334155" stroke-width="1.2"/>
        <rect x="18" y="250" width="314" height="174" rx="10" fill="#111C32" stroke="#334155" stroke-width="1.2"/>
        <rect x="378" y="250" width="294" height="174" rx="10" fill="#132544" stroke="#38BDF8" stroke-width="1.8"/>
        <!-- Row 1 horizontal pipeline arrows -->
        <line x1="216" y1="118" x2="254" y2="118" stroke="#38BDF8" stroke-width="2.5" marker-end="url(#cyanArr)"/>
        <line x1="454" y1="118" x2="492" y2="118" stroke="#38BDF8" stroke-width="2.5" marker-end="url(#cyanArr)"/>
        <!-- Vertical drop from Compute Core to Telemetry & Feedback Loop -->
        <path d="M 354 196 L 354 242" stroke="#2DD4BF" stroke-width="2.5" fill="none" marker-end="url(#mintArr)"/>
        <!-- Feedback curve from Deployment Output back to Model Calibration -->
        <path d="M 590 196 L 590 222 L 116 222 L 116 242" stroke="#38BDF8" stroke-opacity="0.7" stroke-width="2" stroke-dasharray="6 4" fill="none" marker-end="url(#cyanArr)"/>
        <!-- Horizontal link on bottom row -->
        <line x1="336" y1="336" x2="374" y2="336" stroke="#2DD4BF" stroke-width="2.5" marker-end="url(#mintArr)"/>
      </svg>
    </div>

    <div class="d-kicker" data-ppt-role="label">边缘推理数据流架构（HTML 节点文字 100% 原生可编辑 · SVG 仅承载矢量框线与箭头）</div>

    <div class="node" style="left:18px; top:48px; width:196px; height:146px;">
      <div class="nt">多路工业接入</div>
      <div class="nb">同步承接高清线阵相机与传感器流，零拷贝直写片上内存。</div>
      <div class="nv" data-ppt-role="label">PCIe Gen5 x8</div>
    </div>

    <div class="node" style="left:258px; top:48px; width:194px; height:146px;">
      <div class="nt">NPU-X3 推理核</div>
      <div class="nb">原生并发多模型调度，片上显存免换页抖动。</div>
      <div class="nv" data-ppt-role="label" data-fact="B1"></div>
    </div>

    <div class="node" style="left:496px; top:48px; width:176px; height:146px;">
      <div class="nt">产线实时判定</div>
      <div class="nb">毫秒级输出剔除信号并写入质检追溯库。</div>
      <div class="nv" data-ppt-role="label" data-fact="B4"></div>
    </div>

    <div class="node" style="left:18px; top:250px; width:314px; height:174px;">
      <div class="nt">工业级散热与满载稳定性</div>
      <div class="nb">被动风道散热直装存量工控机，无需改造供电与风道；高温温箱连续满载测试结温峰值严格受控，零降频通过客户现场验收。</div>
      <div class="nv" data-ppt-role="label">结温峰值 <span data-fact="B3"></span> · 零降频</div>
    </div>

    <div class="node" style="left:378px; top:250px; width:294px; height:174px;">
      <div class="nt">商业化量产与订单爬坡</div>
      <div class="nb">已完成种子客户机柜多卡联调与驱动冻结，首批行业意向采购框架落地，打通双源封测供应保障规模交付。</div>
      <div class="nv" data-ppt-role="label">目标订单 <span data-fact="B5"></span></div>
    </div>
  </div>

  <!-- Right 42%: Verified Library Hardware Visual + Tight Benchmark Strip -->
  <div class="photo-wrap">
    <img data-asset-slot="p02" alt="Nebula-X3 实测硬件图" />
  </div>

  <div class="spec-strip" data-ppt="card" data-ppt-name="spec-strip">
    <div class="sp">
      <div class="sp-l" data-ppt-role="label">INT8 算力</div>
      <div class="sp-v" data-ppt-role="kpi" data-fact="B1" data-fact-mode="split"></div>
      <div class="sp-s" data-ppt-role="label">单卡半高规格</div>
    </div>
    <div class="sp">
      <div class="sp-l" data-ppt-role="label">典型功耗</div>
      <div class="sp-v" data-ppt-role="kpi" data-fact="B2" data-fact-mode="split"></div>
      <div class="sp-s" data-ppt-role="label">被动风道直替</div>
    </div>
    <div class="sp">
      <div class="sp-l" data-ppt-role="label">P99 延迟</div>
      <div class="sp-v" data-ppt-role="kpi" data-fact="B4" data-fact-mode="split"></div>
      <div class="sp-s" data-ppt-role="label">机柜集群实测</div>
    </div>
  </div>

  <div class="bottom-bar" data-ppt="card" data-ppt-name="bp-takeaway">
    <div class="bottom-txt" data-ppt-role="banner">核心壁垒：以更低功耗与零机房改造成本实现存量边缘节点算力跃升，本轮融资聚焦量产备货与头部客户交付。</div>
  </div>

  <div class="footer-l" data-ppt-role="footer">素材经 library_db 联系表选定 #1 写入原生 p:pic · 架构图节点 100% 原生可编辑文字</div>
  <div class="footer-r" data-ppt-role="footer">02 / 03</div>
</div>
</body>
</html>
"""

SLIDE_03_CONSULTING_FIXED_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<link rel="stylesheet" href="tokens.css" />
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  html, body {
    width: 1280px; height: 720px; overflow: hidden;
    background: #FAF8F5; color: #1C1917;
    font-family: var(--ppt-font-minor);
  }
  .slide { position: relative; width: 1280px; height: 720px; background: #FAF8F5; }
  .top-rule { position: absolute; left: 0; top: 0; width: 1280px; height: 8px; background: #B45309; }
  .eyebrow {
    position: absolute; left: 56px; top: 26px;
    font-size: 12px; font-weight: 700; letter-spacing: 2.2px; color: #B45309; text-transform: uppercase;
  }
  .headline {
    position: absolute; left: 56px; top: 50px; width: 1168px;
    font-family: var(--ppt-font-major); font-size: 29px; font-weight: 700; color: #1C1917;
  }
  .hdr-line { position: absolute; left: 56px; top: 96px; width: 1168px; height: 1.5px; background: #E7E5E4; }

  /* Left Top: Single-Source Native DrawingML Chart (auto-generates SVG preview from JSON) */
  .chart-box {
    position: absolute; left: 56px; top: 118px; width: 492px; height: 286px;
    background: #FFFFFF; border: 1px solid #E7E5E4; border-radius: 10px;
    padding: 12px 14px; box-shadow: 0 3px 12px rgba(28,25,23,0.05);
    display: flex; flex-direction: column;
  }

  .verdict-tight {
    position: absolute; left: 56px; top: 420px; width: 492px; height: 146px;
    background: #FFFBEB; border: 1.5px solid #D97706; border-left: 6px solid #B45309;
    border-radius: 10px; padding: 16px 22px;
    display: flex; flex-direction: column; justify-content: center; gap: 6px;
  }
  .vt-row { display: flex; align-items: baseline; gap: 18px; }
  .vt-num { font-size: 40px; font-weight: 700; color: #B45309; line-height: 1.05; }
  .vt-num .fact-num { font-size: 40px; font-weight: 700; color: #B45309; line-height: 1.05; }
  .vt-num .fact-unit { font-size: 17px; font-weight: 700; color: #78350F; margin-left: 3px; }
  .vt-kpi2 { font-size: 14px; font-weight: 700; color: #92400E; }
  .vt-desc { font-size: 14px; color: #44403C; line-height: 1.45; }

  /* Right 58%: Open Hairline-Divided 3-Step Execution Plan (tag sits 12px beside title, ZERO floating boxes!) */
  .plan-col {
    position: absolute; left: 580px; top: 118px; width: 644px; height: 448px;
    display: flex; flex-direction: column; justify-content: flex-start; gap: 0;
  }
  .plan-kicker {
    font-size: 14px; font-weight: 700; color: #78716C; letter-spacing: 1px;
    padding-bottom: 10px; border-bottom: 1.5px solid #D6D3D1;
  }
  .act-row {
    display: flex; gap: 18px; padding: 18px 0;
    border-bottom: 1px solid #E7E5E4; align-items: flex-start;
  }
  .act-row:last-child { border-bottom: none; }
  .act-num {
    width: 38px; height: 38px; border-radius: 8px;
    background: #FEF3C7; color: #B45309;
    font-size: 17px; font-weight: 800;
    display: flex; align-items: center; justify-content: center; flex-shrink: 0;
  }
  .act-body { flex: 1; display: flex; flex-direction: column; gap: 6px; }
  .act-head-line { display: flex; align-items: center; gap: 12px; }
  .act-head { font-size: 18px; font-weight: 700; color: #1C1917; }
  .act-pill {
    font-size: 12px; font-weight: 700; color: #92400E;
    background: #FEF3C7; padding: 2px 10px; border-radius: 99px;
  }
  .act-txt { font-size: 14px; color: #57534E; line-height: 1.52; }

  .gov-bar {
    position: absolute; left: 56px; top: 584px; width: 1168px; height: 64px;
    background: #FEF3C7; border: 1px solid #FDE68A; border-left: 5px solid #B45309;
    border-radius: 8px; padding: 14px 22px; display: flex; align-items: center;
  }
  .gov-txt { font-size: 15px; font-weight: 700; color: #78350F; }
  .footer-l { position: absolute; left: 56px; top: 672px; font-size: 12px; color: #78716C; }
  .footer-r { position: absolute; right: 56px; top: 672px; font-size: 12px; color: #78716C; }
</style>
</head>
<body>
<div class="slide" data-ppt-slide="3">
  <div class="top-rule" data-ppt="bake"></div>
  <div class="eyebrow" data-ppt-role="eyebrow">03 · MERIDIAN STRATEGY ADVISORY · ROI &amp; EXECUTION PLAN</div>
  <h1 class="headline" data-ppt-role="title">两年单位质检成本压降至基线四成以下，下季度优先冻结光路并按月兑现 ROI</h1>
  <div class="hdr-line" data-ppt="bake"></div>

  <!-- Left Top: Native DrawingML Chart (100% fact-bound, single-source auto SVG preview) -->
  <div class="chart-box" data-ppt="chart" data-ppt-name="roi-chart">
    <script type="application/json">
      {
        "type": "column",
        "title": "单位质检综合成本指数（基线年=100）",
        "categories": ["基线年", "第一年", "第二年"],
        "point_colors": ["#A8A29E", "#D97706", "#B45309"],
        "data_labels": true,
        "gridlines": false,
        "value_axis": false,
        "gap_width": 85,
        "series": [{"name": "成本指数", "values": [{"fact": "C5"}, {"fact": "C6"}, {"fact": "C7"}], "color": "#B45309"}]
      }
    </script>
  </div>

  <!-- Left Bottom: Tight Content-Fitted Verdict Anchor (ZERO inner-box void!) -->
  <div class="verdict-tight" data-ppt="card" data-ppt-name="verdict-anchor">
    <div class="vt-row">
      <div class="vt-num" data-ppt-role="kpi" data-fact="C4" data-fact-mode="split"></div>
      <div class="vt-kpi2" data-ppt-role="label">单线回收期 · 两年累计降本 <span data-fact="C3"></span></div>
    </div>
    <div class="vt-desc">单线人力由 <b data-fact="C1"></b> 收敛至 <b data-fact="C2"></b>，以高缺陷工位为切入口当年即可转正收益。</div>
  </div>

  <!-- Right 58%: Open Editorial Action Plan (tags sit 12px beside headings, crisp hairline rows) -->
  <div class="plan-col">
    <div class="plan-kicker" data-ppt-role="label">下季度三项优先落地动作（责任部门与交付物）</div>

    <div class="act-row">
      <div class="act-num" data-ppt-role="label">01</div>
      <div class="act-body">
        <div class="act-head-line">
          <div class="act-head">产线试点定标与光路硬件冻结</div>
          <div class="act-pill" data-ppt-role="label">生产工艺部 · 第1月</div>
        </div>
        <div class="act-txt">在缺陷率最高的封装检测工位部署双相机采集与标注闭环，冻结光照、镜头与工装夹具参数，输出跨厂区可复制的标准硬件包。</div>
      </div>
    </div>

    <div class="act-row">
      <div class="act-num" data-ppt-role="label">02</div>
      <div class="act-body">
        <div class="act-head-line">
          <div class="act-head">建立缺陷判例复核与灰度更新机制</div>
          <div class="act-pill" data-ppt-role="label">质量中心 · 双周例会</div>
        </div>
        <div class="act-txt">每周抽检复核误报与边界样本，沉淀为可追溯的判例与阈值更新台账，杜绝未经产线验证的模型静默上线影响良率。</div>
      </div>
    </div>

    <div class="act-row">
      <div class="act-num" data-ppt-role="label">03</div>
      <div class="act-body">
        <div class="act-head-line">
          <div class="act-head">财务口径对齐与按月核算单线 ROI</div>
          <div class="act-pill" data-ppt-role="label">财务运营部 · 按月对账</div>
        </div>
        <div class="act-txt">按单线人力节约与良率提升两项硬指标按月对账；达标即自动触发二期扩线预算批复，沉淀工厂智能化投资标准模板。</div>
      </div>
    </div>
  </div>

  <div class="gov-bar" data-ppt="card" data-ppt-name="gov-bar">
    <div class="gov-txt" data-ppt-role="banner">管委会决议：本周审定两条试点产线名单，下周启动双相机采购与样本采集，满月复盘首期降本实绩。</div>
  </div>

  <div class="footer-l" data-ppt-role="footer">MERIDIAN ADVISORY · 同题 1:1 对照稿（通过 visual_critic 框协调与密度门 + fact_lock）</div>
  <div class="footer-r" data-ppt-role="footer">03 / 03</div>
</div>
</body>
</html>
"""


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    tpls = build_corporate_templates(HERE / "templates")
    assets_dir = HERE / "demo_assets"
    build_demo_visual_assets(assets_dir)

    work = OUT_DIR / "_work"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)

    db = work / "library.sqlite"
    entities_p = work / "entities.json"
    entities_p.write_text(
        json.dumps({
            "entities": [{"id": "ent:nebula-x3", "names": ["Nebula-X3"], "not": ["Nebula-X30"]}],
            "path_rules": [{"glob": "prod_nebula_x3/**", "entity": "ent:nebula-x3"}],
        }, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    rc_i, d_i = run_tool("library_db.py", "ingest-assets", "--db", str(db), "--root", str(assets_dir), "--entities", str(entities_p))
    assert rc_i == 0, d_i

    # Unified facts.json (exact same facts as v3.5 showcase)
    facts_p = work / "facts.json"
    facts_p.write_text(
        json.dumps({
            "facts": {
                "F1": {"value": "14.8", "unit": "亿元"},
                "F2": {"value": "99.18", "unit": "%"},
                "F3": {"value": "96.4", "unit": "%"},
                "F4": {"value": "4.2", "unit": "亿元"},
                "F8": {"value": "1.4", "unit": "秒"},
                "F9": {"value": "98.6", "unit": "%"},
                "F10": {"value": "99.4", "unit": "%"},
                "F12": {"value": "34.6", "unit": "%"},
                "B1": {"value": "384", "unit": " TOPS"},
                "B2": {"value": "68", "unit": "W"},
                "B3": {"value": "71.2", "unit": "°C"},
                "B4": {"value": "6.4", "unit": "ms"},
                "B5": {"value": "1.2", "unit": "亿元"},
                "C1": {"value": "12", "unit": "人/线"},
                "C2": {"value": "2", "unit": "人/线"},
                "C3": {"value": "62", "unit": "%"},
                "C4": {"value": "8.5", "unit": "个月"},
                "C5": {"value": "100", "unit": "%"},
                "C6": {"value": "54", "unit": "%"},
                "C7": {"value": "38", "unit": "%"},
            }
        }, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    proj = work / "proj_html_primary"
    rc_p, d_p = run_tool(
        "hermes_ppt.py", "prepare", "--project", str(proj), "--genre", "executive_report",
        "--db", str(db), "--facts", str(facts_p), "--base-pptx", str(tpls["slate_light"]),
    )
    assert rc_p == 0 and (proj / "tokens.css").is_file(), d_p

    # Resolve Nebula-X3 verified media slot (p02) via library_db + selections.json pick #1
    pay_p = proj / "payload.json"
    pay_p.write_text(
        json.dumps({
            "genre": "executive_report",
            "slides": [
                {"page_id": "p01", "intent": "metrics", "claim": "Q3 复盘"},
                {"page_id": "p02", "intent": "evidence_media", "claim": "Nebula-X3", "media": {"entity_id": "ent:nebula-x3", "subject": "Nebula-X3 样卡实拍", "aspect": "4:3", "required": True}},
                {"page_id": "p03", "intent": "summary", "claim": "战略落地"},
            ],
        }, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    rc_r, d_r = run_tool("hermes_ppt.py", "resolve", "--project", str(proj), "--payload", str(pay_p), "--db", str(db))
    assert rc_r == 0 and d_r["metrics"]["pending_contact_sheets"] == 1, d_r

    sel_p = proj / "selections.json"
    sel_p.write_text(json.dumps({"p02": 1}, indent=2), encoding="utf-8")

    # Author 3 bespoke visual-first HTML slides
    src_html = proj / "authored_html"
    src_html.mkdir(parents=True, exist_ok=True)
    (src_html / "01_exec_scorecard.html").write_text(SLIDE_01_EXEC_HTML, encoding="utf-8")
    (src_html / "02_bp_hybrid_arch.html").write_text(SLIDE_02_BP_HYBRID_HTML, encoding="utf-8")
    (src_html / "03_consulting_roi_plan.html").write_text(SLIDE_03_CONSULTING_FIXED_HTML, encoding="utf-8")

    def _has_powerpoint_com() -> bool:
        if sys.platform != "win32":
            return False
        try:
            import win32com.client  # noqa: F401
            import winreg
            with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, "PowerPoint.Application"):
                return True
        except Exception:
            return False

    com_available = _has_powerpoint_com()
    out_pptx = OUT_DIR / "html_primary_3slides_b2.pptx"
    build_args = [
        "hermes_ppt.py", "build", "--engine", "html",
        "--project", str(proj), "--html-dir", str(src_html),
        "--payload", str(proj / "payload.resolved.json"), "--selections", str(sel_p),
        "-o", str(out_pptx), "--facts", str(facts_p),
        "--de-ai", "--force-overwrite",
    ]
    if not com_available:
        build_args.append("--allow-render-skip")

    rc_b, d_b = run_tool(*build_args)
    if com_available:
        assert rc_b == 0, d_b
    else:
        assert rc_b in (0, 3, 4), d_b

    gate_report = json.loads((proj / "gate_work" / "audit" / "gate.json").read_text(encoding="utf-8"))
    renderer_used = gate_report.get("metrics", {}).get("renderer", "none")
    vdiff_path = proj / "gate_work" / "audit" / "visual_diff.json"
    vdiff = json.loads(vdiff_path.read_text(encoding="utf-8")) if vdiff_path.is_file() else {}

    # Copy real PowerPoint COM renders when verified; fall back to HTML ref PNGs only when COM unavailable
    rnd_dir = proj / "gate_work" / "rendered"
    ref_dir = proj / "gate_work" / "ref"
    slide_imgs: list[str] = []
    if renderer_used == "powerpoint_com" and (rnd_dir / "rnd_01.png").is_file():
        out_names = ["slide_01_powerpoint.png", "slide_02_powerpoint.png", "slide_03_powerpoint.png"]
        for idx, fname in enumerate(out_names, 1):
            shutil.copy2(rnd_dir / f"rnd_{idx:02d}.png", OUT_DIR / fname)
            slide_imgs.append(str((OUT_DIR / fname).relative_to(KIT_ROOT)).replace("\\", "/"))
    else:
        out_names = ["slide_01_html_ref.png", "slide_02_html_ref.png", "slide_03_html_ref.png"]
        for idx, fname in enumerate(out_names, 1):
            shutil.copy2(ref_dir / f"ref_{idx:02d}.png", OUT_DIR / fname)
            slide_imgs.append(str((OUT_DIR / fname).relative_to(KIT_ROOT)).replace("\\", "/"))

    cov = json.loads((proj / "gate_work" / "audit" / "coverage.json").read_text(encoding="utf-8"))
    vc_rc, vc_d = run_tool("visual_critic.py", str(proj / "render_work" / "html"))
    assert vc_rc == 0, vc_d

    slides_ssim = [
        {
            "page": int(s["page"]),
            "global_ssim": s["global_ssim"],
            "min_text_bbox_ssim": s["min_text_bbox_ssim"],
        }
        for s in vdiff.get("slides", [])
    ]

    summary = {
        "pptx": str(out_pptx.relative_to(KIT_ROOT)).replace("\\", "/"),
        "size_kb": round(out_pptx.stat().st_size / 1024.0, 1),
        "status": d_b["status"],
        "renderer": renderer_used,
        "visual_verified": bool(gate_report.get("metrics", {}).get("visual_verified")),
        "engine": d_b["metrics"]["engine"],
        "visual_critic_passed": d_b["metrics"]["visual_critic_passed"],
        "avg_active_ratio": vc_d["metrics"]["avg_active_ratio"],
        "native_char_ratio": cov["metrics"].get("native_char_ratio"),
        "rasterized_diagram_chars": cov["metrics"].get("rasterized_diagram_chars", 0),
        "avg_global_ssim": vdiff.get("metrics", {}).get("avg_global_ssim"),
        "slides_ssim": slides_ssim,
        "slides_1x1": slide_imgs,
    }

    shutil.rmtree(work, ignore_errors=True)
    shutil.rmtree(assets_dir, ignore_errors=True)
    (OUT_DIR / "html_primary_metrics.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8", newline="\n"
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
