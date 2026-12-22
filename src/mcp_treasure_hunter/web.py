"""Milestone 5: Friendly local-only web interface bound strictly to 127.0.0.1.

Zero external runtime dependencies (Python standard library only).
Never executes discovered MCP servers, never requires cloud accounts,
and keeps all personal annotations inside the local SQLite database.
"""

from __future__ import annotations

import json
import re
import urllib.parse
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from mcp_treasure_hunter.community import CommunityStore
from mcp_treasure_hunter.db import InventoryDatabase
from mcp_treasure_hunter.discovery import DiscoveryStore
from mcp_treasure_hunter.profiles import (
    EXCLUSIVE_LABELS,
    EXCLUSIVE_TAGS,
    PlatformStore,
    get_exclusive_group,
)
from mcp_treasure_hunter.platforms_datatypes import (
    PLATFORM_KINDS,
    SLUG_RE,
    PlatformDataTypeStore,
    library_query,
    table_exists,
)
from mcp_treasure_hunter.reports import REPORT_TYPES, ReportEngine

INDEX_HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>MCP Treasure Hunter</title>
<style>
  :root {
    --bg: #0f172a; --surface: #1e293b; --surface2: #273549;
    --text: #e2e8f0; --muted: #94a3b8; --accent: #38bdf8;
    --gold: #fbbf24; --danger: #f87171; --ok: #34d399;
    --border: #334155;
  }
  * { box-sizing: border-box; }
  body { margin: 0; font-family: system-ui, -apple-system, Segoe UI, sans-serif; background: var(--bg); color: var(--text); }
  header {
    display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between;
    gap: 1rem; padding: 0.9rem 1.5rem; background: var(--surface); border-bottom: 1px solid var(--border);
  }
  header h1 { margin: 0; font-size: 1.2rem; display: flex; align-items: center; gap: 0.5rem; }
  .pill { font-size: 0.75rem; color: var(--muted); background: var(--surface2); padding: 0.25rem 0.6rem; border-radius: 999px; border: 1px solid var(--border); }
  nav { display: flex; flex-wrap: wrap; gap: 0.4rem; padding: 0.65rem 1.5rem; background: #162033; border-bottom: 1px solid var(--border); }
  nav button {
    background: transparent; color: var(--muted); border: 1px solid transparent;
    padding: 0.45rem 0.9rem; border-radius: 8px; cursor: pointer; font-weight: 600; font-size: 0.9rem;
  }
  nav button.active { background: var(--surface2); color: var(--accent); border-color: var(--border); }
  nav button:hover { color: var(--text); }
  main { max-width: 1120px; margin: 1.25rem auto; padding: 0 1rem 3rem; }
  .toolbar { display: flex; flex-wrap: wrap; gap: 0.6rem; margin-bottom: 1rem; align-items: center; }
  input, select, textarea {
    background: var(--surface); color: var(--text); border: 1px solid var(--border);
    border-radius: 8px; padding: 0.5rem 0.75rem; font-size: 0.92rem;
  }
  button.btn {
    background: var(--surface2); color: var(--text); border: 1px solid var(--border);
    border-radius: 8px; padding: 0.5rem 0.9rem; cursor: pointer; font-weight: 600; font-size: 0.88rem;
  }
  button.btn.primary { background: var(--accent); color: #0b1120; border-color: var(--accent); }
  button.btn.fav { border-color: var(--gold); color: var(--gold); }
  button.btn.small { padding: 0.3rem 0.6rem; font-size: 0.8rem; }
  button.btn:hover { opacity: 0.9; }
  .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(320px, 1fr)); gap: 0.9rem; }
  .card {
    background: var(--surface); border: 1px solid var(--border); border-radius: 12px;
    padding: 1rem; display: flex; flex-direction: column; gap: 0.5rem;
  }
  .card h3 { margin: 0; font-size: 1rem; word-break: break-word; }
  .card .meta { font-size: 0.78rem; color: var(--muted); }
  .card p { margin: 0; font-size: 0.88rem; color: #cbd5e1; line-height: 1.4; }
  .card .reason { font-size: 0.78rem; color: var(--ok); }
  .actions { display: flex; flex-wrap: wrap; gap: 0.4rem; margin-top: auto; padding-top: 0.4rem; }
  .panel { background: var(--surface); border: 1px solid var(--border); border-radius: 12px; padding: 1.25rem; margin-bottom: 1rem; }
  .screen { display: none; }
  .screen.active { display: block; }
  .notice { font-size: 0.82rem; color: var(--muted); padding: 0.55rem 0.8rem; background: #162033; border-left: 3px solid var(--gold); border-radius: 6px; margin: 0.5rem 0; }
  .toast { position: fixed; bottom: 1rem; right: 1rem; background: var(--ok); color: #052e16; padding: 0.6rem 1rem; border-radius: 8px; font-weight: 600; display: none; }
  .badge { display: inline-block; font-size: 0.74rem; padding: 0.15rem 0.5rem; border-radius: 999px; background: var(--surface2); border: 1px solid var(--border); margin-right: 0.25rem; }
  a { color: var(--accent); }
  pre { background: #0b1120; padding: 0.8rem; border-radius: 8px; overflow-x: auto; font-size: 0.82rem; }
</style>
</head>
<body>
<header>
  <h1>MCP Treasure Hunter <span class="pill" id="stats-pill">Loading...</span></h1>
  <div style="display:flex;align-items:center;gap:0.5rem;">
    <label for="profile-select" style="font-size:0.85rem;color:var(--muted);">Profile:</label>
    <select id="profile-select"></select>
  </div>
</header>
<nav id="nav-tabs">
  <button data-screen="discover" class="active">Discover</button>
  <button data-screen="library">Universal Library</button>
  <button data-screen="categories">Browse Categories</button>
  <button data-screen="details">Server Details</button>
  <button data-screen="collection">My Collection</button>
  <button data-screen="profiles">Profiles</button>
  <button data-screen="reports">Reports</button>
</nav>
<main>
  <!-- 1. Discover -->
  <section id="screen-discover" class="screen active">
    <div class="toolbar">
      <button class="btn primary" id="btn-gems">Find My Gems</button>
      <button class="btn" id="btn-surprise">Surprise Me</button>
      <label style="font-size:0.82rem;color:var(--muted);display:flex;align-items:center;gap:0.3rem;">
        <input type="checkbox" id="chk-outside"> Outside my interests
      </label>
      <input type="text" id="explore-query" placeholder="Explore everything (keyword search)..." style="flex:1;min-width:220px;">
      <button class="btn" id="btn-explore">Search</button>
    </div>
    <div id="discover-heading" class="notice">Choose a profile or search the local MCP registry inventory. Local-only — zero MCP servers are executed.</div>
    <div id="discover-results" class="grid"></div>
  </section>

  <!-- 1a. Universal Library (hierarchical Area -> Domain -> Subject -> Topic browser) -->
  <section id="screen-library" class="screen">
    <div class="notice">Universal library taxonomy &amp; functions (independent of personal interests, labels, and tags). Browse Area → Domain → Subject → Topic or filter by Function.</div>
    <div class="toolbar">
      <select id="tax-area" aria-label="Area"></select>
      <select id="tax-domain" aria-label="Domain"></select>
      <select id="tax-subject" aria-label="Subject"></select>
      <select id="tax-topic" aria-label="Topic"></select>
      <select id="fn-select" aria-label="Function"></select>
      <select id="platform-select" aria-label="Platform"></select>
      <select id="datatype-select" aria-label="Data Type"></select>
      <button class="btn primary" id="btn-load-taxonomy">Browse</button>
    </div>
    <div id="tax-breadcrumb" class="meta" style="margin-bottom:0.75rem;"></div>
    <div id="tax-results" class="grid"></div>
    <div class="toolbar" style="margin-top:0.75rem;">
      <button class="btn small" id="btn-tax-prev">Previous</button>
      <span id="tax-page-info" class="meta"></span>
      <button class="btn small" id="btn-tax-next">Next</button>
    </div>
  </section>

  <!-- 1b. Automated Categories (read-only machine-generated suggestions) -->
  <section id="screen-categories" class="screen">
    <div class="notice">Machine-generated automated classification suggestions (read-only). Promoting a server adds it to your personal Investigate queue — nothing is marked Reviewed automatically.</div>
    <div class="toolbar">
      <label for="category-select" style="font-size:0.85rem;color:var(--muted);">Category:</label>
      <select id="category-select"></select>
      <button class="btn primary" id="btn-load-category">Load Candidates</button>
    </div>
    <div id="category-results" class="grid"></div>
  </section>

  <!-- 2. Server Details -->
  <section id="screen-details" class="screen">
    <div id="details-body" class="panel">Select a server from Discover or My Collection to inspect its details, community statistics, labels, and notes.</div>
  </section>

  <!-- 3. My Collection -->
  <section id="screen-collection" class="screen">
    <div class="toolbar">
      <label for="collection-label" style="font-size:0.85rem;color:var(--muted);">Label:</label>
      <select id="collection-label">
        <option value="favourite">⭐ Favourite</option>
        <option value="gem">💎 Gem</option>
        <option value="investigate">🔎 Investigate</option>
        <option value="curiosity">🧐 Curiosity</option>
        <option value="caution">⚠️ Caution</option>
        <option value="reviewed">✅ Reviewed</option>
        <option value="recheck">🔄 Recheck</option>
        <option value="not-interested">🚫 No Interest</option>
        <option value="__previously_discussed__">Previously Discussed</option>
      </select>
      <button class="btn primary" id="btn-load-collection">Refresh</button>
    </div>
    <div id="collection-results" class="grid"></div>
  </section>

  <!-- 4. Profiles -->
  <section id="screen-profiles" class="screen">
    <div class="panel">
      <h2 style="margin-top:0;">Create a Local Profile</h2>
      <div class="toolbar">
        <input id="new-profile-id" placeholder="Profile ID (e.g. tyler)">
        <input id="new-profile-name" placeholder="Display Name (e.g. Tyler)">
        <button class="btn primary" id="btn-create-profile">Create Profile</button>
      </div>
    </div>
    <div class="panel">
      <h2 style="margin-top:0;">Add Interest to Active Profile</h2>
      <div class="toolbar">
        <input id="new-int-name" placeholder="Interest (e.g. Obsidian, Pokemon, Canadian History)" style="min-width:260px;">
        <input id="new-int-desc" placeholder="Keywords / description (optional)" style="flex:1;min-width:220px;">
        <button class="btn primary" id="btn-add-interest">Add Interest</button>
      </div>
      <div id="active-profile-info"></div>
    </div>
  </section>

  <!-- 5. Reports -->
  <section id="screen-reports" class="screen">
    <div class="panel">
      <h2 style="margin-top:0;">Generate Personalized Report</h2>
      <p class="notice">Reports distinguish Verified Facts, Automated Assessments, User Opinions, and Unresolved Questions. Saved inside <code>data/reports/</code> — never modifies an Obsidian vault.</p>
      <div class="toolbar">
        <select id="report-type">
          <option value="favourites">Favourites</option>
          <option value="gems">Gems</option>
          <option value="investigations">Investigations</option>
          <option value="curiosities">Curiosities</option>
          <option value="security-concerns">Security concerns</option>
          <option value="recently-changed">Recently changed</option>
          <option value="unreviewed">Unreviewed</option>
          <option value="recommendations">Recommendations</option>
          <option value="all">All (capped)</option>
        </select>
        <select id="report-format">
          <option value="all">All formats (MD, HTML, CSV, JSON)</option>
          <option value="markdown">Markdown</option>
          <option value="html">HTML</option>
          <option value="csv">CSV</option>
          <option value="json">JSON</option>
        </select>
        <button class="btn primary" id="btn-gen-report">Generate Report</button>
      </div>
      <div id="report-output"></div>
    </div>
  </section>
</main>
<div id="toast" class="toast"></div>

<script>
let currentProfile = '';
let currentServerId = '';
let currentScreen = 'discover';
let lastDiscoverMode = 'explore';

function showToast(msg) {
  const el = document.getElementById('toast');
  el.textContent = msg;
  el.style.display = 'block';
  setTimeout(() => { el.style.display = 'none'; }, 2400);
}

function el(tag, attrs, ...children) {
  const node = document.createElement(tag);
  if (attrs) {
    for (const [k, v] of Object.entries(attrs)) {
      if (k === 'class') node.className = v;
      else if (k === 'onclick') node.onclick = v;
      else if (k === 'href') node.setAttribute('href', v);
      else if (k === 'target') node.setAttribute('target', v);
      else if (k === 'rel') node.setAttribute('rel', v);
      else node.setAttribute(k, v);
    }
  }
  for (const c of children) {
    if (c == null) continue;
    node.appendChild(typeof c === 'string' ? document.createTextNode(c) : c);
  }
  return node;
}

function switchScreen(name) {
  currentScreen = name;
  document.querySelectorAll('nav button').forEach(b => b.classList.toggle('active', b.dataset.screen === name));
  document.querySelectorAll('.screen').forEach(s => s.classList.toggle('active', s.id === 'screen-' + name));
  if (name === 'collection') loadCollection();
  if (name === 'library') initTaxonomyBrowser();
  if (name === 'categories') initCategories();
  if (name === 'profiles') renderActiveProfile();
}

document.querySelectorAll('nav button').forEach(btn => {
  btn.onclick = () => switchScreen(btn.dataset.screen);
});

async function api(path, opts) {
  const res = await fetch(path, opts);
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || ('HTTP ' + res.status));
  return data;
}

async function init() {
  const st = await api('/api/status');
  document.getElementById('stats-pill').textContent = st.total_servers.toLocaleString() + ' servers indexed';
  await refreshProfiles();
  await loadExplore('');
}

function preferredProfileId(profiles) {
  const active = profiles.find(p => (p.interest_count || (p.interests || []).length) > 0 || (p.annotation_count || 0) > 0);
  return active ? active.profile_id : (profiles[0] ? profiles[0].profile_id : '');
}

async function onProfileChanged() {
  renderActiveProfile();
  // Clear stale results from previous profile immediately
  if (currentScreen === 'collection') {
    document.getElementById('collection-results').innerHTML = '';
    await loadCollection();
  } else if (currentScreen === 'discover') {
    document.getElementById('discover-results').innerHTML = '';
    if (lastDiscoverMode === 'gems') await loadGems();
    else if (lastDiscoverMode === 'surprise') await loadSurprise();
    else await loadExplore(document.getElementById('explore-query').value.trim());
  } else if (currentScreen === 'details' && currentServerId) {
    await openDetails(currentServerId);
  }
}

async function refreshProfiles(selectId) {
  const profiles = await api('/api/profiles');
  const sel = document.getElementById('profile-select');
  sel.innerHTML = '';
  for (const p of profiles) {
    const opt = el('option', { value: p.profile_id }, p.display_name + ' (' + p.profile_id + ')');
    sel.appendChild(opt);
  }
  if (profiles.length > 0) {
    currentProfile = selectId || (profiles.some(p => p.profile_id === currentProfile) ? currentProfile : preferredProfileId(profiles));
    sel.value = currentProfile;
  }
  sel.onchange = () => { currentProfile = sel.value; onProfileChanged(); };
  window._profiles = profiles;
  renderActiveProfile();
}

let taxonomyNodes = [];
let functionNodes = [];
let platformNodes = [];
let datatypeNodes = [];
let taxOffset = 0;
const TAX_LIMIT = 30;

function fillTaxSelect(sel, nodes, placeholder) {
  sel.innerHTML = '';
  sel.appendChild(el('option', { value: '' }, placeholder));
  for (const n of nodes) {
    sel.appendChild(el('option', { value: n.taxonomy_id }, n.display_name + ' (' + n.server_count.toLocaleString() + ')'));
  }
}

function selectedTaxId() {
  return document.getElementById('tax-topic').value
    || document.getElementById('tax-subject').value
    || document.getElementById('tax-domain').value
    || document.getElementById('tax-area').value
    || '';
}

function updateTaxChildren(changedLevel) {
  const areaVal = document.getElementById('tax-area').value;
  const domSel = document.getElementById('tax-domain');
  const subSel = document.getElementById('tax-subject');
  const topSel = document.getElementById('tax-topic');
  if (changedLevel === 'area') {
    fillTaxSelect(domSel, taxonomyNodes.filter(n => n.level === 'domain' && n.parent_id === areaVal), 'All domains');
    fillTaxSelect(subSel, [], 'All subjects');
    fillTaxSelect(topSel, [], 'All topics');
  } else if (changedLevel === 'domain') {
    fillTaxSelect(subSel, taxonomyNodes.filter(n => n.level === 'subject' && n.parent_id === domSel.value), 'All subjects');
    fillTaxSelect(topSel, [], 'All topics');
  } else if (changedLevel === 'subject') {
    fillTaxSelect(topSel, taxonomyNodes.filter(n => n.level === 'topic' && n.parent_id === subSel.value), 'All topics');
  }
  taxOffset = 0;
  loadTaxonomyResults();
}

async function initTaxonomyBrowser() {
  if (!taxonomyNodes.length) {
    taxonomyNodes = await api('/api/taxonomy');
    functionNodes = await api('/api/functions');
    platformNodes = await api('/api/platforms');
    datatypeNodes = await api('/api/datatypes');
    fillTaxSelect(document.getElementById('tax-area'), taxonomyNodes.filter(n => n.level === 'area'), 'Select area');
    fillTaxSelect(document.getElementById('tax-domain'), [], 'All domains');
    fillTaxSelect(document.getElementById('tax-subject'), [], 'All subjects');
    fillTaxSelect(document.getElementById('tax-topic'), [], 'All topics');
    const fnSel = document.getElementById('fn-select');
    fnSel.innerHTML = '';
    fnSel.appendChild(el('option', { value: '' }, 'All functions'));
    for (const f of functionNodes) {
      fnSel.appendChild(el('option', { value: f.function_id }, f.display_name + ' (' + f.server_count.toLocaleString() + ')'));
    }
    const plSel = document.getElementById('platform-select');
    const dtSel = document.getElementById('datatype-select');
    plSel.innerHTML = '';
    plSel.appendChild(el('option', { value: '' }, 'All platforms'));
    const kindLabels = { runtime: 'Packaging / runtime', transport: 'Transport', integration: 'Integration platforms' };
    for (const kind of ['runtime', 'transport', 'integration']) {
      const grp = el('optgroup', { label: kindLabels[kind] });
      for (const p of platformNodes.filter(x => x.kind === kind)) {
        grp.appendChild(el('option', { value: p.platform_id }, p.display_name + ' (' + p.server_count.toLocaleString() + ')'));
      }
      plSel.appendChild(grp);
    }
    dtSel.innerHTML = '';
    dtSel.appendChild(el('option', { value: '' }, 'All data types'));
    for (const d of datatypeNodes) {
      dtSel.appendChild(el('option', { value: d.data_type_id }, d.display_name + ' (' + d.server_count.toLocaleString() + ')'));
    }
    plSel.onchange = () => { taxOffset = 0; loadTaxonomyResults(); };
    dtSel.onchange = () => { taxOffset = 0; loadTaxonomyResults(); };
    document.getElementById('tax-area').onchange = () => { updateTaxChildren('area'); };
    document.getElementById('tax-domain').onchange = () => { updateTaxChildren('domain'); };
    document.getElementById('tax-subject').onchange = () => { updateTaxChildren('subject'); };
    document.getElementById('tax-topic').onchange = () => { taxOffset = 0; loadTaxonomyResults(); };
    fnSel.onchange = () => { taxOffset = 0; loadTaxonomyResults(); };
    document.getElementById('btn-load-taxonomy').onclick = () => { taxOffset = 0; loadTaxonomyResults(); };
    document.getElementById('btn-tax-prev').onclick = () => { taxOffset = Math.max(0, taxOffset - TAX_LIMIT); loadTaxonomyResults(); };
    document.getElementById('btn-tax-next').onclick = () => { taxOffset += TAX_LIMIT; loadTaxonomyResults(); };
  }
  await loadTaxonomyResults();
}

async function loadTaxonomyResults() {
  const fnId = document.getElementById('fn-select').value;
  const plId = document.getElementById('platform-select').value;
  const dtId = document.getElementById('datatype-select').value;
  const tid = selectedTaxId();
  const bc = document.getElementById('tax-breadcrumb');
  const container = document.getElementById('tax-results');
  const pageInfo = document.getElementById('tax-page-info');
  if (!fnId && !tid && !plId && !dtId) {
    bc.textContent = 'Select an Area, Domain, Subject, Topic, or Function above to browse universal classifications.';
    container.innerHTML = '';
    pageInfo.textContent = '';
    return;
  }
  const qp = new URLSearchParams();
  if (tid) qp.set('taxonomy', tid);
  if (fnId) qp.set('function', fnId);
  if (plId) qp.set('platform', plId);
  if (dtId) qp.set('data_type', dtId);
  qp.set('limit', TAX_LIMIT);
  qp.set('offset', taxOffset);
  const url = '/api/library?' + qp.toString();
  bc.textContent = fnId ? ('Function: ' + fnId) : ('Path: ' + tid.replaceAll('.', ' → '));
  const data = await api(url);
  const crumbs = [];
  if (tid) crumbs.push('Topic: ' + tid);
  if (fnId) crumbs.push('Function: ' + fnId);
  if (plId) crumbs.push('Platform: ' + plId);
  if (dtId) crumbs.push('Data type: ' + dtId);
  bc.textContent = crumbs.join('  AND  ');
  container.innerHTML = '';
  if (!data.results || !data.results.length) {
    container.appendChild(el('div', { class: 'panel' }, 'No servers currently classified under this node.'));
  } else {
    for (const item of data.results) {
      const card = el('div', { class: 'card' });
      card.appendChild(el('h3', null, item.title || item.registry_id));
      card.appendChild(el('div', { class: 'meta' }, item.registry_id + ' • Source: ' + (item.source_id || 'library') + ' • Confidence: ' + (item.confidence == null ? 'n/a' : item.confidence)));
      card.appendChild(el('p', null, item.description || '(No description provided)'));
      if (item.evidence) card.appendChild(el('div', { class: 'meta' }, 'Evidence: ' + item.evidence));
      card.appendChild(el('div', { class: 'actions' },
        el('button', { class: 'btn small', onclick: () => openDetails(item.registry_id) }, 'Details')
      ));
      container.appendChild(card);
    }
  }
  pageInfo.textContent = data.total ? ((data.offset + 1) + '–' + (data.offset + data.count) + ' of ' + data.total) : '0 results';
  document.getElementById('btn-tax-prev').disabled = data.offset <= 0;
  document.getElementById('btn-tax-next').disabled = !data.has_more;
}

let categoriesLoaded = false;
async function initCategories() {
  const sel = document.getElementById('category-select');
  if (!categoriesLoaded) {
    const cats = await api('/api/categories');
    sel.innerHTML = '';
    for (const c of cats) {
      sel.appendChild(el('option', { value: c.category_id }, c.display_name + ' (' + c.server_count.toLocaleString() + ')'));
    }
    categoriesLoaded = true;
  }
  await loadCategory();
}

async function loadCategory() {
  const cid = document.getElementById('category-select').value;
  if (!cid) return;
  const data = await api('/api/categories/' + encodeURIComponent(cid) + '?profile=' + encodeURIComponent(currentProfile) + '&limit=30');
  const container = document.getElementById('category-results');
  container.innerHTML = '';
  if (!data.results || !data.results.length) {
    container.appendChild(el('div', { class: 'panel' }, 'No automated candidates found for this category.'));
    return;
  }
  for (const item of data.results) {
    const card = el('div', { class: 'card' });
    card.appendChild(el('h3', null, item.title || item.registry_id));
    card.appendChild(el('div', { class: 'meta' }, item.registry_id + ' • Automated suggestion • Confidence: ' + (item.confidence == null ? 'n/a' : item.confidence)));
    card.appendChild(el('p', null, item.description || '(No description provided)'));
    if (item.evidence) card.appendChild(el('div', { class: 'meta' }, 'Rule hit: ' + item.evidence));
    const actions = el('div', { class: 'actions' },
      el('button', { class: 'btn small', onclick: () => openDetails(item.registry_id) }, 'Details'),
      el('button', { class: 'btn small primary', onclick: () => quickLabel(item.registry_id, 'investigate') }, '🔎 Investigate'),
    );
    card.appendChild(actions);
    container.appendChild(card);
  }
}

function renderActiveProfile() {
  const box = document.getElementById('active-profile-info');
  box.innerHTML = '';
  const p = (window._profiles || []).find(x => x.profile_id === currentProfile);
  if (!p) { box.appendChild(el('p', null, 'No profile selected yet. Create one above!')); return; }
  box.appendChild(el('h3', null, p.display_name + ' (' + p.profile_id + ')'));
  if (!p.interests.length) {
    box.appendChild(el('p', { class: 'meta' }, 'No interests added yet. Add interests above so Find My Gems can match servers for you.'));
  } else {
    const ul = el('ul');
    for (const i of p.interests) {
      ul.appendChild(el('li', null, i.display_name + (i.description ? ' — ' + i.description : '')));
    }
    box.appendChild(ul);
  }
}

const EXCLUSIVE_LABEL_OPTS = [
  ['gem', '💎 Gem'],
  ['favourite', '⭐ Favourite'],
  ['investigate', '🔎 Investigate'],
  ['curiosity', '🧐 Curiosity'],
  ['caution', '⚠️ Caution'],
];
const EXCLUSIVE_TAG_OPTS = [
  ['reviewed', '✅ Reviewed'],
  ['recheck', '🔄 Recheck'],
  ['not-interested', '🚫 No Interest'],
];
const LABEL_TEXT = Object.fromEntries([...EXCLUSIVE_LABEL_OPTS, ...EXCLUSIVE_TAG_OPTS]);

function formatLabel(slug) { return LABEL_TEXT[slug] || slug; }

function renderCards(container, items) {
  container.innerHTML = '';
  if (!items || !items.length) {
    container.appendChild(el('div', { class: 'panel' }, 'No servers matched.'));
    return;
  }
  for (const item of items) {
    const card = el('div', { class: 'card' });
    card.appendChild(el('h3', null, item.title || item.registry_id));
    card.appendChild(el('div', { class: 'meta' }, item.registry_id + (item.registry_status ? ' • ' + item.registry_status : '')));
    card.appendChild(el('p', null, item.description || '(No description provided)'));
    if (item.explanation) card.appendChild(el('div', { class: 'reason' }, item.explanation));
    const actions = el('div', { class: 'actions' },
      el('button', { class: 'btn small', onclick: () => openDetails(item.registry_id) }, 'Details'),
      el('button', { class: 'btn small fav', onclick: () => quickLabel(item.registry_id, 'favourite') }, '⭐ Favourite'),
      el('button', { class: 'btn small', onclick: () => quickLabel(item.registry_id, 'gem') }, '💎 Gem'),
      el('button', { class: 'btn small', onclick: () => quickLabel(item.registry_id, 'not-interested') }, '🚫 No Interest'),
    );
    card.appendChild(actions);
    container.appendChild(card);
  }
}

async function quickLabel(rid, label) {
  await api('/api/labels/toggle', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ profile_id: currentProfile, registry_id: rid, label_id: label }),
  });
  showToast('Updated "' + label + '" for ' + rid);
}

async function loadGems() {
  lastDiscoverMode = 'gems';
  const data = await api('/api/discover/gems?profile=' + encodeURIComponent(currentProfile) + '&limit=24');
  document.getElementById('discover-heading').textContent = 'Find My Gems — ' + data.count + ' match(es) for profile "' + currentProfile + '".';
  renderCards(document.getElementById('discover-results'), data.results);
}

async function loadSurprise() {
  lastDiscoverMode = 'surprise';
  const outside = document.getElementById('chk-outside').checked ? '1' : '0';
  const seed = String(Date.now());
  const data = await api('/api/discover/surprise?profile=' + encodeURIComponent(currentProfile) + '&limit=12&seed=' + seed + '&outside=' + outside);
  document.getElementById('discover-heading').textContent = 'Surprise Me (seed ' + seed + ') — ' + data.count + ' discovery pick(s).';
  renderCards(document.getElementById('discover-results'), data.results);
}

async function loadExplore(query) {
  lastDiscoverMode = 'explore';
  const data = await api('/api/discover/explore?profile=' + encodeURIComponent(currentProfile) + '&limit=24&query=' + encodeURIComponent(query));
  document.getElementById('discover-heading').textContent = query ? ('Search "' + query + '" — ' + data.count + ' result(s).') : ('Explore Everything — showing ' + data.count + ' server(s).');
  renderCards(document.getElementById('discover-results'), data.results);
}

function safeExternalUrl(raw) {
  if (!raw || typeof raw !== 'string') return null;
  try {
    const parsed = new URL(raw.trim());
    if (parsed.protocol === 'http:' || parsed.protocol === 'https:') {
      return parsed.href;
    }
  } catch (_) {
    return null;
  }
  return null;
}

function appendExternalLink(parent, label, rawUrl) {
  if (!rawUrl) return;
  const safe = safeExternalUrl(rawUrl);
  if (safe) {
    parent.appendChild(el('p', null, label + ': ', el('a', { href: safe, target: '_blank', rel: 'noopener noreferrer' }, rawUrl)));
  } else {
    parent.appendChild(el('p', { class: 'meta' }, label + ': ' + rawUrl + ' (link disabled: unsafe URL scheme)'));
  }
}

async function setSelection(rid, group, value) {
  await api('/api/selection/set', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ profile_id: currentProfile, registry_id: rid, group: group, value: value }),
  });
  showToast(value ? ('Set ' + group + ' to ' + formatLabel(value)) : ('Cleared ' + group));
}

async function openDetails(rid) {
  currentServerId = rid;
  switchScreen('details');
  const body = document.getElementById('details-body');
  body.textContent = 'Loading...';
  const d = await api('/api/servers/' + encodeURIComponent(rid) + '?profile=' + encodeURIComponent(currentProfile));
  body.innerHTML = '';
  body.appendChild(el('h2', { style: 'margin-top:0;' }, d.server.title || d.server.registry_id));
  body.appendChild(el('div', { class: 'meta' }, d.server.registry_id + ' • Version: ' + (d.server.latest_version || 'unknown') + ' • Status: ' + (d.server.registry_status || 'unknown')));
  body.appendChild(el('p', null, d.server.description || '(No description)'));
  appendExternalLink(body, 'Repository', d.server.repository_url);
  appendExternalLink(body, 'Website', d.server.website_url);

  // Two independent single-choice groups
  const sel = d.selection || { label: null, tag: null, legacy_ambiguous_labels: [], legacy_ambiguous_tags: [] };
  if (sel.legacy_ambiguous_labels.length || sel.legacy_ambiguous_tags.length) {
    const parts = [];
    if (sel.legacy_ambiguous_labels.length) parts.push('labels: ' + sel.legacy_ambiguous_labels.map(formatLabel).join(', '));
    if (sel.legacy_ambiguous_tags.length) parts.push('tags: ' + sel.legacy_ambiguous_tags.map(formatLabel).join(', '));
    body.appendChild(el('div', { class: 'notice' }, 'Legacy multi-selection preserved (' + parts.join(' | ') + '). Choosing an option below replaces only that group.'));
  }

  body.appendChild(el('h3', { style: 'margin-bottom:0.4rem;' }, 'Discovery Label (choose at most one)'));
  const lblBar = el('div', { class: 'actions', style: 'margin-bottom:0.75rem;' });
  for (const [slug, text] of EXCLUSIVE_LABEL_OPTS) {
    const isOn = sel.label === slug;
    lblBar.appendChild(el('button', {
      class: 'btn small' + (isOn ? ' primary' : ''),
      onclick: async () => { await setSelection(rid, 'label', isOn ? null : slug); openDetails(rid); }
    }, text));
  }
  lblBar.appendChild(el('button', {
    class: 'btn small',
    onclick: async () => { await setSelection(rid, 'label', null); openDetails(rid); }
  }, 'Clear'));
  body.appendChild(lblBar);

  body.appendChild(el('h3', { style: 'margin-bottom:0.4rem;' }, 'Review Tag (choose at most one)'));
  const tagBar = el('div', { class: 'actions', style: 'margin-bottom:0.75rem;' });
  for (const [slug, text] of EXCLUSIVE_TAG_OPTS) {
    const isOn = sel.tag === slug;
    tagBar.appendChild(el('button', {
      class: 'btn small' + (isOn ? ' primary' : ''),
      onclick: async () => { await setSelection(rid, 'tag', isOn ? null : slug); openDetails(rid); }
    }, text));
  }
  tagBar.appendChild(el('button', {
    class: 'btn small',
    onclick: async () => { await setSelection(rid, 'tag', null); openDetails(rid); }
  }, 'Clear'));
  body.appendChild(tagBar);

  // Community stats
  body.appendChild(el('h3', null, 'Community Statistics'));
  body.appendChild(el('div', { class: 'notice' }, 'Stars, forks, and download counts are popularity/activity signals only — never proof of security.'));
  body.appendChild(el('button', {
    class: 'btn small',
    onclick: async () => {
      showToast('Fetching read-only community stats...');
      await api('/api/community/fetch', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ registry_id: rid })
      });
      openDetails(rid);
    }
  }, 'Fetch Latest Stats'));
  if (d.community_history && d.community_history.length) {
    const snap = d.community_history[0];
    body.appendChild(el('pre', null, JSON.stringify({
      source: snap.source_type, status: snap.verification_status,
      stars: snap.stars, forks: snap.forks, latest_release: snap.latest_release_tag,
      monthly_downloads: snap.package_downloads_monthly, observed_at: snap.observed_at,
      notes: snap.notes
    }, null, 2)));
  } else {
    body.appendChild(el('p', { class: 'meta' }, 'No community statistics collected yet for this server.'));
  }

  // Notes
  body.appendChild(el('h3', null, 'My Research Notes'));
  const noteInput = el('textarea', { rows: '3', style: 'width:100%;margin-bottom:0.4rem;', placeholder: 'Write a personal note about this server...' });
  body.appendChild(noteInput);
  body.appendChild(el('button', {
    class: 'btn primary small',
    onclick: async () => {
      if (!noteInput.value.trim()) return;
      await api('/api/notes', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ profile_id: currentProfile, registry_id: rid, content: noteInput.value.trim() })
      });
      showToast('Note saved');
      openDetails(rid);
    }
  }, 'Save Note'));
  for (const n of (d.notes || [])) {
    body.appendChild(el('div', { class: 'card', style: 'margin-top:0.5rem;' },
      el('div', { class: 'meta' }, n.updated_at),
      el('p', null, n.content)
    ));
  }
}

async function loadCollection() {
  const lbl = document.getElementById('collection-label').value;
  const container = document.getElementById('collection-results');
  if (lbl === '__previously_discussed__') {
    const data = await api('/api/notes/previously-discussed?profile=' + encodeURIComponent(currentProfile) + '&limit=100&offset=0');
    container.innerHTML = '';
    if (!data.results || !data.results.length) {
      container.appendChild(el('div', { class: 'panel' }, 'No previously discussed discoveries recorded for this profile.'));
      return;
    }
    for (const item of data.results) {
      const card = el('div', { class: 'card' });
      card.appendChild(el('h3', null, item.title || item.registry_id));
      card.appendChild(el('div', { class: 'meta' }, item.registry_id + (item.registry_status ? ' • ' + item.registry_status : '') + ' • Previously Discussed'));
      if (item.historical_categories) card.appendChild(el('div', { class: 'meta' }, 'Historical category: ' + item.historical_categories));
      card.appendChild(el('p', null, item.description || '(No description provided)'));
      if (item.labels && item.labels.length) {
        const badges = el('div');
        for (const l of item.labels) badges.appendChild(el('span', { class: 'badge' }, formatLabel(l)));
        card.appendChild(badges);
      }
      if (item.note_content) card.appendChild(el('pre', null, item.note_content));
      card.appendChild(el('div', { class: 'actions' },
        el('button', { class: 'btn small', onclick: () => openDetails(item.registry_id) }, 'Details')
      ));
      container.appendChild(card);
    }
    return;
  }
  const data = await api('/api/collection?profile=' + encodeURIComponent(currentProfile) + '&label=' + encodeURIComponent(lbl));
  renderCards(container, data.results);
}

document.getElementById('btn-gems').onclick = loadGems;
document.getElementById('btn-surprise').onclick = loadSurprise;
document.getElementById('btn-explore').onclick = () => loadExplore(document.getElementById('explore-query').value.trim());
document.getElementById('explore-query').onkeydown = (e) => { if (e.key === 'Enter') loadExplore(e.target.value.trim()); };
document.getElementById('btn-load-collection').onclick = loadCollection;
document.getElementById('btn-load-category').onclick = loadCategory;
document.getElementById('category-select').onchange = loadCategory;

document.getElementById('btn-create-profile').onclick = async () => {
  const pid = document.getElementById('new-profile-id').value.trim();
  const pname = document.getElementById('new-profile-name').value.trim();
  if (!pid || !pname) return;
  await api('/api/profiles', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ profile_id: pid, display_name: pname })
  });
  document.getElementById('new-profile-id').value = '';
  document.getElementById('new-profile-name').value = '';
  showToast('Created profile ' + pid);
  await refreshProfiles(pid);
};

document.getElementById('btn-add-interest').onclick = async () => {
  const name = document.getElementById('new-int-name').value.trim();
  const desc = document.getElementById('new-int-desc').value.trim();
  if (!name || !currentProfile) return;
  await api('/api/profiles/' + encodeURIComponent(currentProfile) + '/interests', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ display_name: name, description: desc })
  });
  document.getElementById('new-int-name').value = '';
  document.getElementById('new-int-desc').value = '';
  showToast('Added interest "' + name + '"');
  await refreshProfiles(currentProfile);
};

document.getElementById('btn-gen-report').onclick = async () => {
  const rtype = document.getElementById('report-type').value;
  const rfmt = document.getElementById('report-format').value;
  const out = await api('/api/reports/export', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ profile_id: currentProfile, report_type: rtype, format: rfmt })
  });
  const box = document.getElementById('report-output');
  box.innerHTML = '';
  box.appendChild(el('p', { class: 'reason' }, 'Exported ' + out.exported_files.length + ' file(s):'));
  box.appendChild(el('pre', null, out.exported_files.join('\n')));
};

init().catch(err => showToast('Error: ' + err.message));
</script>
</body>
</html>
"""


_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_CATEGORY_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
_TAXONOMY_ID_RE = re.compile(r"^[a-z0-9][a-z0-9.-]{0,127}$")


def _parse_bounded_int(raw: str, name: str, minimum: int, maximum: int | None = None) -> int:
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(f"Invalid integer for {name}: {raw!r}") from exc
    if value < minimum:
        raise ValueError(f"{name} must be >= {minimum}")
    if maximum is not None and value > maximum:
        raise ValueError(f"{name} must be <= {maximum}")
    return value


def is_safe_external_url(url: str | None) -> bool:
    """Allow only http:// and https:// external URLs."""
    if not url or not isinstance(url, str):
        return False
    parsed = urllib.parse.urlparse(url.strip())
    return parsed.scheme.lower() in ("http", "https") and bool(parsed.netloc)


def _is_loopback_host_header(host_header: str | None) -> bool:
    if not host_header:
        return True
    parsed = urllib.parse.urlparse(f"http://{host_header.strip()}")
    return (parsed.hostname or "").lower() in _LOOPBACK_HOSTS


def _is_loopback_origin_header(origin_header: str | None) -> bool:
    if not origin_header:
        return True
    parsed = urllib.parse.urlparse(origin_header.strip())
    return (
        parsed.scheme.lower() == "http"
        and (parsed.hostname or "").lower() in _LOOPBACK_HOSTS
    )


def _ensure_default_profile(db: InventoryDatabase) -> None:
    store = PlatformStore(db)
    if not store.list_profiles():
        store.create_profile("default", "Explorer")


class _LocalHTTPServer(ThreadingHTTPServer):
    """Loopback HTTP server with strict exclusive port binding (safe on Windows)."""

    allow_reuse_address = False


def create_server(
    db_path: str | Path,
    host: str = "127.0.0.1",
    port: int = 8765,
    export_dir: str | Path = Path("data") / "reports",
) -> ThreadingHTTPServer:
    if host != "127.0.0.1":
        raise ValueError("Local web UI must bind strictly to 127.0.0.1 for safety.")

    with InventoryDatabase(db_path) as db:
        _ensure_default_profile(db)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_json(self, payload: Any, status: int = 200) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0") or "0")
            if length <= 0:
                return {}
            return json.loads(self.rfile.read(length).decode("utf-8"))

        def do_GET(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)

            if not _is_loopback_host_header(self.headers.get("Host")):
                self._send_json({"error": "Forbidden: non-loopback Host header"}, status=403)
                return

            if path == "/" or path == "/index.html":
                raw = INDEX_HTML.encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return

            try:
                with InventoryDatabase(db_path) as db:
                    if path == "/api/status":
                        self._send_json(
                            {
                                "total_servers": db.count_servers(),
                                "status_breakdown": db.status_breakdown(),
                            }
                        )
                        return

                    if path == "/api/profiles":
                        store = PlatformStore(db)
                        profs = store.list_profiles()
                        for p in profs:
                            p["interest_count"] = len(p.get("interests") or [])
                            p["annotation_count"] = int(
                                db.conn.execute(
                                    "SELECT COUNT(*) FROM server_annotations WHERE profile_id = ? AND review_status = 'active'",
                                    (p["profile_id"],),
                                ).fetchone()[0]
                            )
                        self._send_json(profs)
                        return

                    if path in ("/api/platforms", "/api/datatypes"):
                        is_plat = path == "/api/platforms"
                        if not table_exists(db.conn, "platform_types" if is_plat else "data_types"):
                            self._send_json([])
                            return
                        store = PlatformDataTypeStore(db, create_schema=False)
                        if is_plat:
                            kind = qs.get("kind", [None])[0]
                            if kind is not None and kind not in PLATFORM_KINDS:
                                self._send_json({"error": f"Invalid kind: {kind!r}"}, status=400)
                                return
                            self._send_json(store.list_platforms(kind))
                        else:
                            self._send_json(store.list_data_types())
                        return

                    if path.startswith("/api/platforms/") or path.startswith("/api/datatypes/"):
                        is_plat = path.startswith("/api/platforms/")
                        slug = urllib.parse.unquote(path.split("/", 3)[3])
                        if not SLUG_RE.match(slug):
                            self._send_json({"error": f"Invalid {'platform_id' if is_plat else 'data_type_id'}: {slug!r}"}, status=400)
                            return
                        limit = _parse_bounded_int(qs.get("limit", ["30"])[0], "limit", minimum=1, maximum=100)
                        offset = _parse_bounded_int(qs.get("offset", ["0"])[0], "offset", minimum=0)
                        ttable, tcol = ("platform_types", "platform_id") if is_plat else ("data_types", "data_type_id")
                        if not table_exists(db.conn, ttable) or db.conn.execute(
                            f"SELECT 1 FROM {ttable} WHERE {tcol} = ?", (slug,)
                        ).fetchone() is None:
                            self._send_json({"error": f"Unknown {tcol}: {slug}"}, status=404)
                            return
                        data = library_query(
                            db.conn,
                            platform_ids=[slug] if is_plat else None,
                            data_type_ids=None if is_plat else [slug],
                            limit=limit,
                            offset=offset,
                        )
                        data[tcol] = slug
                        self._send_json(data)
                        return

                    if path == "/api/library":
                        limit = _parse_bounded_int(qs.get("limit", ["30"])[0], "limit", minimum=1, maximum=100)
                        offset = _parse_bounded_int(qs.get("offset", ["0"])[0], "offset", minimum=0)
                        tax_id = qs.get("taxonomy", [""])[0] or None
                        fn_id = qs.get("function", [""])[0] or None
                        plat_ids = [v for raw in qs.get("platform", []) for v in raw.split(",") if v]
                        dt_ids = [v for raw in qs.get("data_type", []) for v in raw.split(",") if v]
                        if len(plat_ids) > 20 or len(dt_ids) > 20:
                            self._send_json({"error": "Too many filter values (max 20 per dimension)"}, status=400)
                            return
                        if tax_id is not None and not _TAXONOMY_ID_RE.match(tax_id):
                            self._send_json({"error": f"Invalid taxonomy: {tax_id!r}"}, status=400)
                            return
                        for label, value in [("function", fn_id), *[("platform", v) for v in plat_ids], *[("data_type", v) for v in dt_ids]]:
                            if value is not None and not SLUG_RE.match(value):
                                self._send_json({"error": f"Invalid {label}: {value!r}"}, status=400)
                                return
                        checks = [
                            ("taxonomy", "taxonomy_nodes", "taxonomy_id", [tax_id] if tax_id else []),
                            ("function", "function_types", "function_id", [fn_id] if fn_id else []),
                            ("platform", "platform_types", "platform_id", plat_ids),
                            ("data_type", "data_types", "data_type_id", dt_ids),
                        ]
                        for label, ttable, tcol, values in checks:
                            for v in values:
                                if not table_exists(db.conn, ttable) or db.conn.execute(
                                    f"SELECT 1 FROM {ttable} WHERE {tcol} = ?", (v,)
                                ).fetchone() is None:
                                    self._send_json({"error": f"Unknown {label}: {v}"}, status=404)
                                    return
                        self._send_json(
                            library_query(
                                db.conn,
                                taxonomy_id=tax_id,
                                function_id=fn_id,
                                platform_ids=plat_ids or None,
                                data_type_ids=dt_ids or None,
                                limit=limit,
                                offset=offset,
                            )
                        )
                        return

                    if path.startswith("/api/servers/") and path.endswith("/classification"):
                        rid = urllib.parse.unquote(path[len("/api/servers/") : -len("/classification")])
                        if not rid or len(rid) > 300 or not re.match(r"^[A-Za-z0-9._/@:-]+$", rid):
                            self._send_json({"error": f"Invalid registry_id: {rid!r}"}, status=400)
                            return
                        if db.conn.execute("SELECT 1 FROM servers WHERE registry_id = ?", (rid,)).fetchone() is None:
                            self._send_json({"error": f"Unknown registry_id: {rid}"}, status=404)
                            return
                        plats = dt = []
                        if table_exists(db.conn, "platform_types"):
                            plats = PlatformDataTypeStore(db, create_schema=False).platforms_for_server(rid)
                        if table_exists(db.conn, "data_types"):
                            dt = PlatformDataTypeStore(db, create_schema=False).data_types_for_server(rid)
                        self._send_json({"registry_id": rid, "platforms": plats, "data_types": dt})
                        return

                    if path == "/api/functions":
                        has_fn = db.conn.execute(
                            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='function_types'"
                        ).fetchone()
                        if has_fn is None:
                            self._send_json([])
                            return
                        rows = db.conn.execute(
                            """
                            SELECT f.function_id, f.display_name, f.description,
                                   COUNT(DISTINCT a.registry_id) AS server_count
                            FROM function_types f
                            LEFT JOIN server_function_assignments a ON a.function_id = f.function_id
                            GROUP BY f.function_id, f.display_name, f.description
                            ORDER BY server_count DESC, f.function_id ASC
                            """
                        ).fetchall()
                        self._send_json([dict(r) for r in rows])
                        return

                    if path.startswith("/api/functions/"):
                        fid = urllib.parse.unquote(path[len("/api/functions/") :])
                        if not _CATEGORY_ID_RE.match(fid):
                            self._send_json({"error": f"Invalid function_id: {fid!r}"}, status=400)
                            return
                        limit = _parse_bounded_int(qs.get("limit", ["30"])[0], "limit", minimum=1, maximum=100)
                        offset = _parse_bounded_int(qs.get("offset", ["0"])[0], "offset", minimum=0)
                        has_fn = db.conn.execute(
                            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='function_types'"
                        ).fetchone()
                        if has_fn is None:
                            self._send_json({"error": f"Unknown function_id: {fid}"}, status=404)
                            return
                        exists = db.conn.execute(
                            "SELECT 1 FROM function_types WHERE function_id = ?", (fid,)
                        ).fetchone()
                        if exists is None:
                            self._send_json({"error": f"Unknown function_id: {fid}"}, status=404)
                            return
                        total = int(
                            db.conn.execute(
                                "SELECT COUNT(DISTINCT registry_id) FROM server_function_assignments WHERE function_id = ?",
                                (fid,),
                            ).fetchone()[0]
                        )
                        rows = db.conn.execute(
                            """
                            SELECT s.registry_id, s.name, s.title, s.description,
                                   s.registry_status, s.repository_url,
                                   a.source_id, a.confidence, a.evidence, a.rule_version
                            FROM server_function_assignments a
                            JOIN servers s ON s.registry_id = a.registry_id
                            WHERE a.function_id = ?
                            ORDER BY COALESCE(a.confidence, 0) DESC, s.registry_id ASC
                            LIMIT ? OFFSET ?
                            """,
                            (fid, limit, offset),
                        ).fetchall()
                        results = [dict(r) for r in rows]
                        self._send_json(
                            {
                                "function_id": fid,
                                "limit": limit,
                                "offset": offset,
                                "total": total,
                                "has_more": (offset + len(results)) < total,
                                "count": len(results),
                                "results": results,
                            }
                        )
                        return

                    if path == "/api/taxonomy":
                        has_tax = db.conn.execute(
                            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='taxonomy_nodes'"
                        ).fetchone()
                        if has_tax is None:
                            self._send_json([])
                            return
                        rows = db.conn.execute(
                            """
                            SELECT n.taxonomy_id, n.level, n.parent_id, n.display_name, n.description,
                                   COUNT(DISTINCT a.registry_id) AS server_count
                            FROM taxonomy_nodes n
                            LEFT JOIN server_taxonomy_assignments a ON a.taxonomy_id = n.taxonomy_id
                            GROUP BY n.taxonomy_id, n.level, n.parent_id, n.display_name, n.description
                            ORDER BY n.taxonomy_id ASC
                            """
                        ).fetchall()
                        self._send_json([dict(r) for r in rows])
                        return

                    if path.startswith("/api/taxonomy/"):
                        tid = urllib.parse.unquote(path[len("/api/taxonomy/") :])
                        if not _TAXONOMY_ID_RE.match(tid) or ".." in tid:
                            self._send_json({"error": f"Invalid taxonomy_id: {tid!r}"}, status=400)
                            return
                        limit = _parse_bounded_int(qs.get("limit", ["30"])[0], "limit", minimum=1, maximum=100)
                        offset = _parse_bounded_int(qs.get("offset", ["0"])[0], "offset", minimum=0)
                        has_tax = db.conn.execute(
                            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='taxonomy_nodes'"
                        ).fetchone()
                        if has_tax is None:
                            self._send_json({"error": f"Unknown taxonomy_id: {tid}"}, status=404)
                            return
                        exists = db.conn.execute(
                            "SELECT 1 FROM taxonomy_nodes WHERE taxonomy_id = ?", (tid,)
                        ).fetchone()
                        if exists is None:
                            self._send_json({"error": f"Unknown taxonomy_id: {tid}"}, status=404)
                            return
                        total = int(
                            db.conn.execute(
                                "SELECT COUNT(DISTINCT registry_id) FROM server_taxonomy_assignments WHERE taxonomy_id = ?",
                                (tid,),
                            ).fetchone()[0]
                        )
                        rows = db.conn.execute(
                            """
                            SELECT s.registry_id, s.name, s.title, s.description,
                                   s.registry_status, s.repository_url,
                                   a.source_id, a.confidence, a.evidence, a.rule_version
                            FROM server_taxonomy_assignments a
                            JOIN servers s ON s.registry_id = a.registry_id
                            WHERE a.taxonomy_id = ?
                            ORDER BY COALESCE(a.confidence, 0) DESC, s.registry_id ASC
                            LIMIT ? OFFSET ?
                            """,
                            (tid, limit, offset),
                        ).fetchall()
                        results = [dict(r) for r in rows]
                        self._send_json(
                            {
                                "taxonomy_id": tid,
                                "limit": limit,
                                "offset": offset,
                                "total": total,
                                "has_more": (offset + len(results)) < total,
                                "count": len(results),
                                "results": results,
                            }
                        )
                        return

                    if path == "/api/categories":
                        has_cats = db.conn.execute(
                            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='categories'"
                        ).fetchone()
                        if has_cats is None:
                            self._send_json([])
                            return
                        rows = db.conn.execute(
                            """
                            SELECT c.category_id, c.display_name, c.description,
                                   COUNT(DISTINCT a.registry_id) AS server_count
                            FROM categories c
                            LEFT JOIN automated_classifications a ON a.category_id = c.category_id
                            GROUP BY c.category_id, c.display_name, c.description
                            ORDER BY server_count DESC, c.category_id ASC
                            """
                        ).fetchall()
                        self._send_json([dict(r) for r in rows])
                        return

                    if path.startswith("/api/categories/"):
                        cid = urllib.parse.unquote(path[len("/api/categories/") :])
                        if not _CATEGORY_ID_RE.match(cid):
                            self._send_json({"error": f"Invalid category_id: {cid!r}"}, status=400)
                            return
                        limit = _parse_bounded_int(qs.get("limit", ["30"])[0], "limit", minimum=1, maximum=100)
                        offset = _parse_bounded_int(qs.get("offset", ["0"])[0], "offset", minimum=0)
                        has_cats = db.conn.execute(
                            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='categories'"
                        ).fetchone()
                        if has_cats is not None:
                            cat_exists = db.conn.execute(
                                "SELECT 1 FROM categories WHERE category_id = ?", (cid,)
                            ).fetchone()
                            if cat_exists is None:
                                self._send_json({"error": f"Unknown category: {cid}"}, status=404)
                                return
                        has_ac = db.conn.execute(
                            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='automated_classifications'"
                        ).fetchone()
                        if has_ac is None:
                            self._send_json(
                                {
                                    "category_id": cid,
                                    "limit": limit,
                                    "offset": offset,
                                    "total": 0,
                                    "has_more": False,
                                    "count": 0,
                                    "results": [],
                                }
                            )
                            return
                        total = int(
                            db.conn.execute(
                                "SELECT COUNT(*) FROM automated_classifications WHERE category_id = ?",
                                (cid,),
                            ).fetchone()[0]
                        )
                        rows = db.conn.execute(
                            """
                            SELECT s.registry_id, s.name, s.title, s.description,
                                   s.registry_status, s.repository_url,
                                   a.confidence, a.evidence, a.source_name
                            FROM automated_classifications a
                            JOIN servers s ON s.registry_id = a.registry_id
                            WHERE a.category_id = ?
                            ORDER BY COALESCE(a.confidence, 0) DESC, s.registry_id ASC
                            LIMIT ? OFFSET ?
                            """,
                            (cid, limit, offset),
                        ).fetchall()
                        results = [
                            {**dict(r), "classification_type": "automated_suggestion"}
                            for r in rows
                        ]
                        self._send_json(
                            {
                                "category_id": cid,
                                "limit": limit,
                                "offset": offset,
                                "total": total,
                                "has_more": (offset + len(results)) < total,
                                "count": len(results),
                                "results": results,
                            }
                        )
                        return

                    if path == "/api/discover/gems":
                        profile_id = qs.get("profile", ["default"])[0]
                        limit = int(qs.get("limit", ["20"])[0])
                        items = DiscoveryStore(db).gems(profile_id, limit=limit)
                        self._send_json({"mode": "gems", "count": len(items), "results": items})
                        return

                    if path == "/api/discover/explore":
                        profile_id = qs.get("profile", ["default"])[0]
                        query = qs.get("query", [""])[0]
                        limit = int(qs.get("limit", ["20"])[0])
                        items = DiscoveryStore(db).explore(profile_id, query=query, limit=limit)
                        self._send_json({"mode": "explore", "count": len(items), "results": items})
                        return

                    if path == "/api/discover/surprise":
                        profile_id = qs.get("profile", ["default"])[0]
                        seed = qs.get("seed", ["treasure"])[0]
                        limit = int(qs.get("limit", ["10"])[0])
                        outside = qs.get("outside", ["0"])[0] == "1"
                        items = DiscoveryStore(db).surprise(
                            profile_id, seed=seed, limit=limit, exclude_interests=outside
                        )
                        self._send_json({"mode": "surprise", "count": len(items), "results": items})
                        return

                    if path.startswith("/api/servers/"):
                        rid = urllib.parse.unquote(path[len("/api/servers/") :])
                        profile_id = qs.get("profile", ["default"])[0]
                        row = db.conn.execute(
                            "SELECT registry_id, name, title, description, latest_version, registry_status, repository_url, website_url, updated_at FROM servers WHERE registry_id = ?",
                            (rid,),
                        ).fetchone()
                        if row is None:
                            self._send_json({"error": f"Unknown server: {rid}"}, status=404)
                            return
                        pstore = PlatformStore(db)
                        cstore = CommunityStore(db)
                        self._send_json(
                            {
                                "server": dict(row),
                                "selection": pstore.get_selection_state(rid, profile_id),
                                "annotations": pstore.get_annotations(rid, profile_id),
                                "notes": pstore.list_notes(profile_id, rid),
                                "community_history": cstore.get_history(rid),
                                "community_references": cstore.list_references(rid),
                            }
                        )
                        return

                    if path == "/api/notes/previously-discussed":
                        profile_id = qs.get("profile", ["default"])[0]
                        limit = _parse_bounded_int(qs.get("limit", ["50"])[0], "limit", minimum=1, maximum=100)
                        offset = _parse_bounded_int(qs.get("offset", ["0"])[0], "offset", minimum=0)
                        rows = db.conn.execute(
                            """
                            SELECT n.note_id, n.registry_id, n.content, n.tags_json, n.updated_at,
                                   s.name, s.title, s.description, s.registry_status, s.repository_url
                            FROM research_notes n
                            JOIN servers s ON s.registry_id = n.registry_id
                            WHERE n.profile_id = ?
                              AND n.tags_json LIKE '%"previously-discussed"%'
                            ORDER BY n.updated_at DESC, n.registry_id ASC
                            LIMIT ? OFFSET ?
                            """,
                            (profile_id, limit, offset),
                        ).fetchall()
                        total = int(
                            db.conn.execute(
                                """
                                SELECT COUNT(*) FROM research_notes
                                WHERE profile_id = ? AND tags_json LIKE '%"previously-discussed"%'
                                """,
                                (profile_id,),
                            ).fetchone()[0]
                        )
                        results: list[dict[str, Any]] = []
                        for r in rows:
                            labels = [
                                lr[0]
                                for lr in db.conn.execute(
                                    """
                                    SELECT label_id FROM server_annotations
                                    WHERE profile_id = ? AND registry_id = ? AND review_status = 'active'
                                    ORDER BY label_id ASC
                                    """,
                                    (profile_id, r["registry_id"]),
                                ).fetchall()
                            ]
                            hist_cats = ""
                            for line in (r["content"] or "").splitlines():
                                if line.startswith("Historical categories:"):
                                    hist_cats = line.split(":", 1)[1].strip()
                                    break
                            results.append(
                                {
                                    "registry_id": r["registry_id"],
                                    "name": r["name"],
                                    "title": r["title"],
                                    "description": r["description"],
                                    "registry_status": r["registry_status"],
                                    "repository_url": r["repository_url"],
                                    "historical_categories": hist_cats,
                                    "labels": labels,
                                    "note_id": r["note_id"],
                                    "note_content": r["content"],
                                    "updated_at": r["updated_at"],
                                }
                            )
                        self._send_json(
                            {
                                "profile_id": profile_id,
                                "limit": limit,
                                "offset": offset,
                                "total": total,
                                "has_more": (offset + len(results)) < total,
                                "count": len(results),
                                "results": results,
                            }
                        )
                        return

                    if path == "/api/collection":
                        profile_id = qs.get("profile", ["default"])[0]
                        label_id = qs.get("label", ["favourite"])[0]
                        rows = db.conn.execute(
                            """
                            SELECT s.registry_id, s.name, s.title, s.description, s.registry_status, s.repository_url
                            FROM server_annotations a
                            JOIN servers s ON s.registry_id = a.registry_id
                            WHERE a.profile_id = ? AND a.label_id = ? AND a.review_status = 'active'
                            ORDER BY a.updated_at DESC, s.registry_id ASC
                            LIMIT 100
                            """,
                            (profile_id, label_id),
                        ).fetchall()
                        self._send_json({"label": label_id, "count": len(rows), "results": [dict(r) for r in rows]})
                        return

                self._send_json({"error": "Not found"}, status=404)
            except ValueError as exc:
                self._send_json({"error": str(exc)}, status=400)
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=500)

        def do_POST(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            if not _is_loopback_host_header(self.headers.get("Host")):
                self._send_json({"error": "Forbidden: non-loopback Host header"}, status=403)
                return
            if not _is_loopback_origin_header(self.headers.get("Origin")):
                self._send_json({"error": "Forbidden: cross-origin POST rejected"}, status=403)
                return
            try:
                body = self._read_json()
                with InventoryDatabase(db_path) as db:
                    if path == "/api/profiles":
                        store = PlatformStore(db)
                        prof = store.create_profile(body["profile_id"], body["display_name"])
                        self._send_json(prof, status=201)
                        return

                    if path.startswith("/api/profiles/") and path.endswith("/interests"):
                        pid = urllib.parse.unquote(path[len("/api/profiles/") : -len("/interests")])
                        name = str(body["display_name"]).strip()
                        slug = name.lower().replace(" ", "-")
                        rec = PlatformStore(db).add_interest(pid, slug, name, str(body.get("description", "")))
                        self._send_json(rec, status=201)
                        return

                    if path == "/api/selection/set":
                        store = PlatformStore(db)
                        state = store.set_exclusive_selection(
                            registry_id=body["registry_id"],
                            profile_id=body["profile_id"],
                            group=body["group"],
                            value=body.get("value"),
                            explanation=body.get("explanation"),
                        )
                        self._send_json(state)
                        return

                    if path == "/api/labels/toggle":
                        store = PlatformStore(db)
                        pid = body["profile_id"]
                        rid = body["registry_id"]
                        lid = body["label_id"]
                        group = get_exclusive_group(lid)
                        existing = [
                            a for a in store.get_annotations(rid, pid)
                            if a["label_id"] == lid and a["source"] == "user"
                        ]
                        if group is not None:
                            if existing:
                                state = store.set_exclusive_selection(rid, pid, group, None)
                                self._send_json({"action": "removed", "label_id": lid, "selection": state})
                            else:
                                state = store.set_exclusive_selection(rid, pid, group, lid)
                                self._send_json({"action": "added", "label_id": lid, "selection": state})
                        else:
                            if existing:
                                store.remove_annotation(rid, pid, lid, source="user")
                                self._send_json({"action": "removed", "label_id": lid})
                            else:
                                rec = store.annotate_server(rid, pid, lid, source="user")
                                self._send_json({"action": "added", "annotation": rec})
                        return

                    if path == "/api/notes":
                        rec = PlatformStore(db).add_note(
                            body["profile_id"], body["registry_id"], body["content"], body.get("tags")
                        )
                        self._send_json(rec, status=201)
                        return

                    if path == "/api/community/fetch":
                        res = CommunityStore(db).fetch_all_for_server(body["registry_id"])
                        self._send_json(res)
                        return

                    if path == "/api/reports/export":
                        rtype = body.get("report_type", "favourites")
                        if rtype not in REPORT_TYPES:
                            raise ValueError(f"Invalid report_type: {rtype}")
                        rfmt = body.get("format", "all")
                        files = ReportEngine(db).export_report(
                            profile_id=body["profile_id"],
                            report_type=rtype,
                            out_dir=export_dir,
                            fmt=rfmt,
                        )
                        self._send_json({"exported_files": files})
                        return

                self._send_json({"error": "Not found"}, status=404)
            except (KeyError, ValueError) as exc:
                self._send_json({"error": str(exc)}, status=400)
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=500)

    return _LocalHTTPServer((host, port), Handler)


def serve(
    db_path: str | Path = Path("data") / "inventory.db",
    port: int = 8765,
    open_browser: bool = True,
) -> None:
    try:
        server = create_server(db_path=db_path, host="127.0.0.1", port=port)
    except OSError as exc:
        print(
            f"Error: Could not bind to 127.0.0.1:{port} ({exc}). "
            f"Another process may already be using this port — try passing --port {port + 1}.",
            flush=True,
        )
        raise SystemExit(1) from exc
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    print(f"MCP Treasure Hunter local web UI running at {url} (Ctrl+C to stop)")
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
