'use strict';

const api = window.ocoos;
const $ = selector => document.querySelector(selector);
const escape = value => String(value ?? '').replace(/[&<>"']/g, mark => ({
  '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
})[mark]);
const pathName = path => String(path).split(/[\\/]/).at(-1);
const number = value => Number(value).toLocaleString();
const countLabel = (count, label) => count + ' ' + label + (count === 1 ? '' : 's');
const sqlQuote = (name, quote = '"') => quote + String(name).split(quote).join(quote + quote) + quote;
const literal = value => value === null ? 'NULL' : typeof value === 'number' ? String(value) : "'" + String(value).replace(/'/g, "''") + "'";
const button = (label, action, cls = 'button small', value = '') =>
  '<button type="button" data-action="' + action + '" data-value="' + escape(value) + '" class="' + cls + '">' + label + '</button>';
const option = (value, label = value, selected = false) =>
  '<option value="' + escape(value) + '"' + (selected ? ' selected' : '') + '>' + escape(label) + '</option>';
const input = (label, name, value = '', attributes = '', wide = false) =>
  '<label class="field' + (wide ? ' wide' : '') + '"><span>' + escape(label) + '</span><input name="' + name +
  '" value="' + escape(value) + '" ' + attributes + '></label>';
const select = (label, name, contents, wide = false) =>
  '<label class="field' + (wide ? ' wide' : '') + '"><span>' + escape(label) + '</span><select name="' + name + '">' + contents + '</select></label>';
const panel = (title, content, actions = '') =>
  '<section class="panel"><div class="panel-heading"><h2>' + title + '</h2>' + actions + '</div>' + content + '</section>';
const empty = message => '<div class="empty">' + escape(message) + '</div>';
const title = (name, details, actions = '') =>
  '<div class="workspace-head"><div><h1>' + name + '</h1><p>' + escape(details) + '</p></div><div class="head-actions">' + actions + '</div></div>';
const engines = {postgresql: 'PostgreSQL', mysql: 'MySQL / MariaDB', sqlserver: 'SQL Server', firebird: 'Firebird', custom: 'Custom JDBC'};
const formats = {
  xlsx: 'Excel workbook (.xlsx)', csv: 'CSV (.csv)', tsv: 'TSV (.tsv)', txt: 'Tabular text (.txt)',
  json: 'JSON (.json)', jsonl: 'JSON Lines (.jsonl)', parquet: 'Parquet (.parquet)', html: 'HTML (.html)',
  md: 'Markdown (.md)', xml: 'XML (.xml)', docx: 'Word (.docx)', pdf: 'PDF (.pdf)', sql: 'SQLite SQL script (.sql)',
  sqlite: 'SQLite database (.sqlite)', duckdb: 'DuckDB database (.duckdb)', jdbc: 'Existing server table'
};
const actions = {
  trim: 'Trim whitespace', case: 'Change letter case', filter: 'Filter rows', sort: 'Sort rows',
  deduplicate: 'Remove duplicate rows', select: 'Select columns', rename: 'Rename a column',
  cast: 'Change column type', fill: 'Fill missing values', replace: 'Replace text', aggregate: 'Group and aggregate',
  join: 'Join another input', append: 'Append another input'
};
const model = {
  view: 'explore', tab: 'sql', resultsTab: 'rows', sources: [], history: [], saved: [],
  active: null, tables: [], table: null, description: null, sql: '', result: null, selection: null,
  profile: null, explain: null, cell: null, search: '', sort: null, platform: 'darwin',
  flow: {inputs: [], steps: []}, flowResult: null, differences: null, task: null, output: null
};

function connection() { return model.sources.find(item => item.id === model.active); }
function currentSource() { return connection()?.source; }
function currentTable() { return model.table && {table: model.table.name, schema: model.table.schema}; }
function sourceLabel(item) { return item.source.engine && engines[item.source.engine] || item.source.kind || 'Local file'; }
function valueText(value) {
  if (value === null) return 'NULL';
  if (typeof value === 'object') {
    if (value.$integer) return value.$integer;
    if (value.$float) return value.$float;
    if (value.$binary_base64 !== undefined) return 'Binary · ' + value.$binary_base64.length + ' base64 characters';
    return JSON.stringify(value);
  }
  return String(value);
}
function booleanFlag(value) { return value ? 'Yes' : 'No'; }
function setStatus(message, error = false, output = null) {
  $('#status').textContent = message;
  $('#status').title = message;
  $('#statusbar').classList.toggle('error', error);
  model.output = output;
  $('#reveal').hidden = !output;
}
function persist() {
  void api.state({sources: model.sources, history: model.history, saved: model.saved}).catch(error => setStatus(error.message, true));
}
async function run(action, args, progress) {
  if (model.task) throw Error('An operation is running. Wait for it to finish or cancel it.');
  const id = crypto.randomUUID();
  model.task = id;
  $('#cancel').hidden = false;
  if (progress) setStatus(progress);
  try {
    return await api.run({id, action, args});
  } finally {
    model.task = null;
    $('#cancel').hidden = true;
  }
}
function sourceOptions({other = false, remote = false} = {}) {
  return model.sources.filter(item => (!other || item.id !== model.active) &&
    (!remote || engines[item.source.engine])).map(item => option(item.id, item.label)).join('');
}

function sidebar() {
  $('#sources').innerHTML = model.sources.map(item =>
    '<button class="source' + (item.id === model.active ? ' active' : '') +
    '" data-action="source" data-value="' + escape(item.id) + '" title="' + escape(item.label) +
    '"><span class="mark" aria-hidden="true">' + (item.source.path ? '◧' : '◇') +
    '</span><span>' + escape(item.label) + '<small>' + escape(sourceLabel(item)) + '</small></span></button>'
  ).join('');
  renderTree();
}
function renderTree() {
  const filter = $('#table-filter').value.toLowerCase();
  let namespace = '';
  const items = model.tables.map((table, index) => {
    if (!(table.name + ' ' + (table.schema || '')).toLowerCase().includes(filter)) return '';
    let header = '';
    if (namespace !== (table.schema || '')) {
      namespace = table.schema || '';
      header = namespace ? '<div class="namespace">' + escape(namespace) + '</div>' : '';
    }
    const selected = model.table?.name === table.name && model.table?.schema === table.schema;
    return header + '<button class="tree-item' + (selected ? ' active' : '') +
      '" data-action="table" data-value="' + index + '" title="' + escape(table.name) +
      '"><span class="mark" aria-hidden="true">' + (table.kind.toLowerCase().includes('view') ? '◇' : '▦') +
      '</span><span>' + escape(table.name) + '</span></button>';
  }).join('');
  $('#tree').innerHTML = items || empty(filter ? 'No matching tables.' : 'No tables loaded.');
  $('#environment').textContent = currentSource()?.path ? 'Offline workspace' : 'Database connection';
}

function render() {
  $('#navigation').querySelectorAll('button').forEach(element =>
    element.classList.toggle('current', element.dataset.value === model.view));
  sidebar();
  if (model.view === 'explore') explore();
  if (model.view === 'prepare') prepare();
  if (model.view === 'compare') compareView();
  if (model.view === 'saved') savedView();
  inspector();
}
function tabbar(items, current, action) {
  return '<div class="tabbar" role="group">' + items.map(([value, label]) =>
    button(label, action, current === value ? 'current' : '', value)).join('') + '</div>';
}
function explore() {
  const item = connection();
  const heading = title('Query workspace', item ? item.label + (model.table ? '  /  ' + model.table.name : '') : 'Open a data source to get started',
    button('Source options', 'source-options') + button('Backup', 'backup') +
    button('Export', 'export', 'button small outline'));
  const tabs = tabbar([['sql','SQL editor'],['schema','Schema'],['relationships','Relationships']],
                      model.tab, 'tab');
  if (model.tab === 'schema') {
    $('#workspace').innerHTML = heading + tabs + (model.description ? panel('Columns',
      metadataTable(model.description.columns) + (model.description.ddl ? '<pre class="ddl">' + escape(model.description.ddl) + '</pre>' : ''))
      : empty('Select a table to inspect its schema.'));
    return;
  }
  if (model.tab === 'relationships') {
    $('#workspace').innerHTML = heading + tabs + relationships();
    return;
  }
  const shortcut = model.platform === 'darwin' ? '⌘ ↵' : 'Ctrl ↵';
  const tools = '<div class="toolbar">' + button('▶ Run query', 'run', 'button small primary') +
    button('Format', 'format') + button('Explain', 'explain') + button('Builder', 'builder') +
    button('Save query', 'save-query', 'button small ghost') + '<span class="label">' + shortcut + '</span></div>';
  const editor = '<section class="query-panel" aria-label="SQL editor">' + tools +
    '<div class="editor-wrap"><pre id="line-nums" aria-hidden="true"></pre>' +
    '<div class="code-layer"><pre id="highlight" aria-hidden="true"></pre><textarea id="sql" aria-label="SQL query" ' +
    'spellcheck="false" autocapitalize="off" autocomplete="off" wrap="off"></textarea></div></div></section>';
  const resultTabs = tabbar([['rows','Results'],['profile','Profile'],['chart','Chart']], model.resultsTab, 'results-tab');
  $('#workspace').innerHTML = heading + tabs + editor + '<section class="results-panel" aria-label="Query results">' +
    '<div class="results-toolbar">' + resultTabs + '<div class="grid-actions"><input id="grid-search" aria-label="Search preview" ' +
    'placeholder="Search preview" value="' + escape(model.search) + '"><select id="row-limit" aria-label="Preview row limit">' +
    [100,500,1000,5000].map(n => option(n, n + ' rows', n === (model.limit || 500))).join('') +
    '</select></div></div><div class="results-content" id="results"></div><div class="result-footer" id="result-footer"></div></section>';
  const sql = $('#sql');
  sql.value = model.sql;
  sql.addEventListener('input', editorDisplay);
  sql.addEventListener('scroll', editorScroll);
  sql.addEventListener('keydown', event => {
    if (event.key === 'Tab' && !event.shiftKey && !event.metaKey && !event.ctrlKey) {
      event.preventDefault();
      sql.setRangeText('  ', sql.selectionStart, sql.selectionEnd, 'end');
      editorDisplay();
    }
    if (event.key === ' ' && event.ctrlKey && !event.metaKey) {
      event.preventDefault();
      completion();
    }
  });
  $('#grid-search').addEventListener('input', event => {model.search = event.target.value; results();});
  $('#row-limit').addEventListener('change', event => {model.limit = Number(event.target.value);});
  editorDisplay();
  results();
}
function editorDisplay() {
  const source = $('#sql');
  if (!source) return;
  model.sql = source.value;
  const tokens = /(--[^\n]*|\/\*[\s\S]*?\*\/|'(?:''|[^'])*'|\b(?:SELECT|FROM|WHERE|ORDER BY|GROUP BY|WITH|AS|JOIN|ON|LIMIT|HAVING|DESC|ASC|DISTINCT|AND|OR|NULL|CASE|WHEN|THEN|ELSE|END|COUNT|AVG|SUM|IN|OFFSET|MAX|MIN)\b|\b\d+(?:\.\d+)?\b)/ig;
  let result = '';
  let offset = 0;
  for (const match of model.sql.matchAll(tokens)) {
    const value = match[0];
    const type = value.startsWith('--') || value.startsWith('/*') ? 'co' : value.startsWith("'") ? 'st' : /^\d/.test(value) ? 'nu' : 'kw';
    result += escape(model.sql.slice(offset, match.index)) + '<span class="' + type + '">' + escape(value) + '</span>';
    offset = match.index + value.length;
  }
  $('#highlight').innerHTML = result + escape(model.sql.slice(offset)) + '\n';
  $('#line-nums').textContent = model.sql.split('\n').map((line,index) => index + 1).join('\n') + '\n';
  editorScroll();
}
function editorScroll() {
  const sql = $('#sql');
  if (!sql) return;
  $('#highlight').scrollTop = sql.scrollTop;
  $('#highlight').scrollLeft = sql.scrollLeft;
  $('#line-nums').scrollTop = sql.scrollTop;
}
function completion() {
  const editor = $('#sql');
  const start = editor.selectionStart;
  const prefix = editor.value.slice(0,start).match(/[\p{L}\d_]*$/u)[0];
  const matches = [...model.tables.map(table => table.name), ...(model.description?.columns.map(col => col.name) || []),
    'SELECT','FROM','WHERE','ORDER BY','GROUP BY','LIMIT'].filter(value => value.toLowerCase().startsWith(prefix.toLowerCase()));
  if (!matches.length) return;
  showDialog('SQL completion', select('Insert', 'value', [...new Set(matches)].map(value => option(value)).join('')),
    'Insert', values => {
      editor.setRangeText(values.value, start-prefix.length, start, 'end');
      editorDisplay();
      editor.focus();
    });
}
function metadataTable(columns) {
  return '<table><thead><tr><th>Column</th><th>Type</th><th>Required</th><th>Default</th><th>Primary key</th></tr></thead><tbody>' +
    columns.map(col => '<tr><td>' + escape(col.name) + '</td><td>' + escape(col.type || 'Dynamic') + '</td><td>' +
      booleanFlag(col.not_null) + '</td><td>' + escape(col.default ?? '—') + '</td><td>' + escape(col.primary_key_order || '—') +
      '</td></tr>').join('') + '</tbody></table>';
}
function relationships() {
  const details = model.description;
  if (!details) return empty('Select a table to see its relationships.');
  const foreign = details.foreign_keys || [];
  const self = '<div class="relationship-card"><strong>' + escape(details.name) + '</strong>' +
    details.columns.map(col => '<p>' + escape(col.name) + '</p>').join('') + '</div>';
  const links = foreign.map(link => '<div class="relationships"><span class="quiet">→</span><div class="relationship-card"><strong>' +
    escape(link.table || link.pktable_name) + '</strong><p>' + escape(link.from || link.fkcolumn_name) +
    ' → ' + escape(link.to || link.pkcolumn_name) + '</p></div></div>').join('');
  return panel('Foreign-key relationships', '<div class="panel-body relationships">' + self + links +
    (links ? '' : '<span class="quiet">No foreign keys reported for this table.</span>') + '</div>');
}
function grid(result, interactive = false) {
  if (!result) return empty('Run a query to see results.');
  let indexed = result.rows.map((row, index) => ({row, index}));
  if (interactive && model.search) {
    const term = model.search.toLowerCase();
    indexed = indexed.filter(({row}) => row.some(value => valueText(value).toLowerCase().includes(term)));
  }
  if (interactive && model.sort) {
    const {column, direction} = model.sort;
    indexed.sort((left, right) => {
      const a = left.row[column]; const b = right.row[column];
      const difference = typeof a === 'number' && typeof b === 'number'
        ? a-b : valueText(a).localeCompare(valueText(b), undefined, {numeric:true});
      return difference * direction;
    });
  }
  const head = result.columns.map((name, index) => {
    const type = result.types?.[index];
    const sort = interactive && model.sort?.column === index ? (model.sort.direction === 1 ? ' ↑' : ' ↓') : '';
    const label = escape(name + sort) + (type ? '<small>' + escape(type) + '</small>' : '');
    return '<th>' + (interactive ? button(label, 'sort-grid', '', index) : label) + '</th>';
  }).join('');
  const rows = indexed.map(({row,index}) => '<tr><td class="index">' + (index+1) + '</td>' +
    row.map((value,column) => {
      let classes = value === null ? 'null' : typeof value === 'number' ? 'numeric' : '';
      if (interactive && model.cell?.row === index && model.cell?.column === column) classes += ' active';
      const click = interactive ? ' data-action="cell" data-value="' + index + '/' + column + '"' : '';
      return '<td class="' + classes + '"' + click + '>' + escape(valueText(value)) + '</td>';
    }).join('') + '</tr>').join('');
  return '<table><thead><tr><th class="index">#</th>' + head + '</tr></thead><tbody>' + rows + '</tbody></table>' +
    (rows ? '' : empty('No matching rows.'));
}
function results() {
  if (!$('#results')) return;
  let inner;
  if (model.explain) {
    inner = '<div class="panel-heading">Query plan ' + button('Back to results', 'clear-explain') + '</div>' + grid(model.explain);
  } else if (model.resultsTab === 'profile') {
    if (model.profile) {
      inner = '<div class="panel-heading">' + number(model.profile.rows_scanned) + ' rows scanned' +
        (model.profile.complete ? '' : ' · preview') + button('Scan full result', 'profile-full') + '</div>' +
        grid({columns:['Column','Type','Nulls','Blanks','Distinct','Minimum','Maximum'],
          rows: model.profile.columns.map(col => [
            col.name,col.type,col.nulls,col.blanks,(col.distinct_capped ? '≥ ' : '') + number(col.distinct),col.min,col.max
          ])});
    } else {
      inner = empty('Run a query to profile its result.');
    }
  } else if (model.resultsTab === 'chart') {
    inner = model.result?.rows.length ? '<div class="chart-wrap"><div class="action-row">' +
      select('Category','chart-x',model.result.columns.map((name,i) => option(i,name)).join('')) +
      select('Value','chart-y',model.result.columns.map((name,i) => option(i,name,i === Math.min(2,model.result.columns.length-1))).join('')) +
      '</div><canvas id="chart" role="img" aria-label="Bar chart of query result"></canvas></div>' : empty('Run a query to chart its result.');
  } else {
    inner = grid(model.result, true);
  }
  $('#results').innerHTML = inner;
  const result = model.result;
  $('#result-footer').textContent = result ? number(result.rows.length) + (result.has_more ? '+ rows' : ' rows') +
    ' in preview  ·  ' + result.columns.length + ' columns' : 'Query results';
  if ($('#chart')) {
    $('#results').querySelectorAll('select').forEach(select => select.addEventListener('change', chart));
    requestAnimationFrame(chart);
  }
}
function chart() {
  const canvas = $('#chart');
  if (!canvas) return;
  const x = Number($('[name="chart-x"]').value);
  const y = Number($('[name="chart-y"]').value);
  const rows = model.result.rows.slice(0,12).map(row => [valueText(row[x]), Number(valueText(row[y]))]).filter(row => Number.isFinite(row[1]));
  const width = canvas.clientWidth || 500;
  const height = canvas.clientHeight || 220;
  canvas.width = width * devicePixelRatio;
  canvas.height = height * devicePixelRatio;
  const context = canvas.getContext('2d');
  context.scale(devicePixelRatio, devicePixelRatio);
  context.font = '11px system-ui';
  context.fillStyle = '#c5b9db';
  if (!rows.length) { context.fillText('Select a numeric value column.',12,35); return; }
  const min = Math.min(0,...rows.map(row => row[1]));
  const max = Math.max(0,...rows.map(row => row[1]));
  const range = max-min || 1;
  const margin = 35;
  const bottom = height-32;
  const scale = (bottom-15)/range;
  const zero = bottom+min*scale;
  const bar = (width-margin-10)/rows.length;
  context.strokeStyle = '#514365';
  context.beginPath(); context.moveTo(margin,zero); context.lineTo(width-6,zero); context.stroke();
  rows.forEach(([label,value],index) => {
    const left = margin + index*bar + bar*.16;
    context.fillStyle = value >= 0 ? '#b6a0fa' : '#e4a1bb';
    context.fillRect(left,Math.min(zero,zero-value*scale),bar*.68,Math.max(1,Math.abs(value*scale)));
    context.fillStyle = '#d5cae9';
    context.fillText(label.slice(0,9),left,bottom+19,bar*.96);
    context.fillText(String(value),left,Math.max(12, Math.min(height-38,zero-value*scale-5)),bar*.96);
  });
}
function inspector() {
  const view = $('#inspector');
  const metadata = model.description;
  const cell = model.cell;
  let detail = '';
  if (cell && model.result) {
    const name = model.result.columns[cell.column];
    const value = model.result.rows[cell.row]?.[cell.column];
    detail = '<div class="inspect-block"><h2>Selected value</h2><p>' + escape(name) + '</p><pre class="value-preview">' +
      escape(value === null ? 'NULL' : typeof value === 'object' ? JSON.stringify(value,null,2) : valueText(value)) +
      '</pre><div class="action-row">' + button('Edit cell','edit-cell') + '</div></div>';
  }
  if (model.view === 'prepare') {
    view.innerHTML = '<div class="inspect-head">Workflow</div><div class="inspect-block"><p>Add source tables, arrange steps, then preview or export the result.</p></div>' +
      '<div class="inspect-block"><h2>Inputs</h2><p>' + model.flow.inputs.length + ' tables</p><h2>Steps</h2><p>' + model.flow.steps.length + ' transformations</p></div>';
    return;
  }
  view.innerHTML = '<div class="inspect-head">Inspector</div>' + detail + (metadata ?
    '<div class="inspect-block"><h2>' + escape(metadata.name) + '</h2><p>' + escape(metadata.schema || metadata.catalog || 'Table') +
    ' · ' + metadata.columns.length + ' columns</p></div><div class="inspect-block"><h2>Columns</h2><dl class="key-list">' +
    metadata.columns.map(col => '<div><dt title="' + escape(col.name) + '">' + escape(col.name) +
      '</dt><dd class="type-badge">' + escape(col.type || 'Dynamic') + '</dd></div>').join('') +
    '</dl></div><div class="inspect-block"><h2>Keys &amp; indexes</h2><p>' + countLabel(metadata.foreign_keys?.length || 0, 'foreign key reference') +
    '</p><p>' + (metadata.indexes?.length === 1 ? '1 index entry' : (metadata.indexes?.length || 0) + ' index entries') + '</p></div>'
    : '<div class="inspect-block"><p>Select a table or result cell to inspect it.</p></div>');
}

async function openSource(id, loadFirst = true) {
  const item = model.sources.find(candidate => candidate.id === id);
  if (!item) return;
  model.active = id;
  model.table = null; model.description = null; model.result = null; model.selection = null;
  model.tables = []; model.profile = null; model.cell = null; model.explain = null;
  render();
  try {
    model.tables = await run('tables',{source:item.source},'Opening ' + item.label + '…');
  } catch (error) {
    render();
    throw error;
  }
  if (loadFirst && model.tables.length) await selectTable(0);
  else {
    render();
    setStatus(number(model.tables.length) + ' tables and views.');
  }
}
async function addLocal(path, options = {}) {
  if (!path) return;
  const familiar = model.sources.find(item => item.source.path === path && !Object.keys(options).length);
  if (familiar) {
    await openSource(familiar.id);
    return;
  }
  const detected = (await run('detect',{paths:[path]},'Identifying the file…'))[0];
  const item = {id: crypto.randomUUID(),label:pathName(path),source:{path, ...options}};
  if (detected.direct) item.source.kind = detected.format;
  if (detected.format === 'access' || detected.format === 'h2') item.source.engine = detected.format;
  if (options.kind) item.source.kind = options.kind;
  model.sources.push(item);
  model.view = 'explore';
  persist();
  await openSource(item.id);
}
function tableRef(table, source = currentSource()) {
  const quote = source?.engine === 'mysql' ? String.fromCharCode(96) : '"';
  return [table.schema, table.name].filter(Boolean).map(part => sqlQuote(part,quote)).join('.');
}
async function selectTable(index) {
  const entry = model.tables[index];
  if (!entry) return;
  model.table = entry;
  model.description = await run('describe',{source:currentSource(), ...currentTable()},'Reading table structure…');
  model.sql = 'SELECT *\nFROM ' + tableRef(entry) + ';';
  model.search = ''; model.sort = null;
  await execute(currentTable(), false);
}
async function execute(selection, history = true) {
  if (!currentSource()) throw Error('Open a data source first.');
  model.result = await run('query',{source:currentSource(), ...selection, limit:model.limit || 500},'Running query…');
  model.selection = selection; model.cell = null; model.profile = null; model.explain = null; model.sort = null;
  model.resultsTab = 'rows'; model.tab = 'sql';
  if (history) {
    model.history.unshift({time:new Date().toISOString(),label:connection().label,sql:selection.sql || model.sql});
    model.history.length = Math.min(100,model.history.length);
    persist();
  }
  render();
  setStatus(number(model.result.rows.length) + (model.result.has_more ? '+ rows available' : ' rows returned') + '.');
}
function selectedQuery() {
  const editor = $('#sql');
  if (editor && editor.selectionStart !== editor.selectionEnd) return editor.value.slice(editor.selectionStart,editor.selectionEnd);
  return model.sql;
}
function useCurrentSelection() {
  if (!currentSource()) throw Error('Open a data source first.');
  return {source:currentSource(), ...(model.selection || (model.sql.trim() ? {sql:model.sql} : currentTable()))};
}
async function profile(full = false) {
  if (!model.selection) { results(); return; }
  model.profile = await run('profile',{...useCurrentSelection(),limit:full ? 0 : 10000},'Profiling the result…');
  results();
  setStatus(number(model.profile.rows_scanned) + ' rows profiled.');
}

let dialogHandler = null;
function showDialog(name, content, submit, success) {
  $('#dialog-title').textContent = name;
  $('#dialog-body').innerHTML = content + '<p class="dialog-error" id="dialog-error" hidden></p>';
  $('#dialog-submit').textContent = submit;
  $('#dialog-submit').hidden = !submit;
  dialogHandler = success;
  if (!$('#dialog').open) $('#dialog').showModal();
}
$('#dialog-form').addEventListener('submit', async event => {
  event.preventDefault();
  if (!dialogHandler) return;
  const values = Object.fromEntries(new FormData(event.target));
  const handler = dialogHandler;
  $('#dialog-submit').disabled = true;
  try {
    const keep = await handler(values);
    if (keep !== false) $('#dialog').close();
  } catch (error) {
    $('#dialog-error').hidden = false;
    $('#dialog-error').textContent = error.message.replace(/^Error invoking remote method '[^']+': Error: /,'');
  } finally {
    $('#dialog-submit').disabled = false;
  }
});
function connectDialog() {
  showDialog('Connect to a database',select('Engine','engine',Object.entries(engines).map(([key,label]) => option(key,label)).join('')) +
    '<div id="connection-fields"></div>','Connect',async values => {
    const source = {engine:values.engine,user:values.user,password:values.password};
    if (values.engine === 'custom') {
      if (!jarPaths.length) throw Error('Choose the JDBC library files.');
      source.jdbc = {driver:values.driver,jars:jarPaths,url:values.url};
    } else {
      Object.assign(source,{host:values.host,port:values.port,database:values.database,tls:values.tls === 'on'});
    }
    const id = crypto.randomUUID();
    const display = values.name || engines[values.engine] + (values.database ? ' · ' + values.database : '');
    const tables = await run('tables',{source},'Connecting to ' + display + '…');
    model.sources.push({id,label:display,source});
    model.active = id; model.tables = tables; model.table = null; model.description = null;
    model.selection = null; model.result = null; model.view = 'explore';
    persist();
    if (tables.length) await selectTable(0);
    else render();
    setStatus('Connected to ' + display + '.');
  });
  let jarPaths = [];
  const engine = $('#dialog-form [name="engine"]');
  const fields = () => {
    const value = engine.value;
    const defaults = {postgresql:'5432',mysql:'3306',sqlserver:'1433',firebird:'3050'};
    $('#connection-fields').innerHTML = '<div class="form-grid">' +
      input('Connection name','name','','placeholder="Optional"',true) +
      (value === 'custom' ?
        input('JDBC URL','url','','required placeholder="jdbc:…"',true) +
        input('Driver class','driver','','required placeholder="org.example.Driver"',true) +
        '<div class="wide">' + button('Choose libraries','choose-jars') + ' <span id="jar-count" class="help"></span></div>'
      : input('Host','host','localhost','required') + input('Port','port',defaults[value],'required inputmode="numeric"') +
        input('Database','database','','required',true) +
        '<label class="input-check wide"><input name="tls" type="checkbox" checked> Verify encrypted connection</label>') +
      input('User','user','','autocomplete="off"') + input('Password','password','','type="password" autocomplete="new-password"') +
      '</div>';
    $('#connection-fields').querySelector('[data-action="choose-jars"]')?.addEventListener('click',async () => {
      jarPaths = await api.open('jar') || [];
      $('#jar-count').textContent = jarPaths.length + ' selected';
    });
  };
  engine.addEventListener('change', fields);
  fields();
}
function sourceDialog() {
  const item = connection();
  if (!item?.source.path) {
    connectDialog();
    return;
  }
  const available = ['sqlite','duckdb','csv','tsv','xlsx','excel-legacy','ods','json','jsonl','parquet','dbf','pdf','report','xml'];
  showDialog('Source options','<p>' + escape(item.label) + '</p><div class="form-grid">' +
    select('File format','kind',option('','Detect automatically',!item.source.kind) +
      available.map(value => option(value,value,item.source.kind === value)).join('')) +
    input('Sheet or PDF table number','sheet',item.source.sheet || '') +
    input('Field delimiter','delimiter',item.source.delimiter || '','maxlength="1"') +
    input('Text encoding','encoding',item.source.encoding || 'utf-8-sig') +
    select('PDF extraction','report_mode',option('tables','Ruled tables',item.source.report_mode !== 'text') +
      option('text','Spaced text',item.source.report_mode === 'text')) +
    '<label class="input-check"><input name="read_only" type="checkbox"' + (item.source.read_only?' checked':'') + '> Disable cell edits</label></div>',
    'Reload',async values => {
      for (const name of ['kind','sheet','delimiter','encoding','report_mode']) item.source[name] = values[name] || undefined;
      item.source.read_only = values.read_only === 'on';
      persist();
      await openSource(item.id);
    });
}
function builder() {
  if (!model.description || !model.table) throw Error('Select a table for the query builder.');
  const fields = model.description.columns.map(col => col.name);
  showDialog('Build a query','<div class="form-grid">' +
    input('Columns, separated by commas','columns',fields.join(', '),'',true) +
    select('Filter column','filter',option('','No filter') + fields.map(col => option(col)).join('')) +
    select('Operator','operator',['=','!=','>','>=','<','<=','contains','is null'].map(op => option(op)).join('')) +
    input('Filter value','value','','',true) +
    select('Sort column','sort',option('','Original order') + fields.map(col => option(col)).join('')) +
    select('Direction','direction',option('ASC','Ascending')+option('DESC','Descending'))+'</div>',
    'Insert SQL',values => {
      const names = values.columns.split(',').map(col => col.trim()).filter(Boolean);
      if (!names.length || names.some(name => !fields.includes(name))) throw Error('Choose columns from this table.');
      const q = name => sqlQuote(name, currentSource()?.engine === 'mysql' ? String.fromCharCode(96) : '"');
      let sql = 'SELECT ' + names.map(q).join(', ') + '\nFROM ' + tableRef(model.table);
      if (values.filter) {
        if (values.operator === 'is null') sql += '\nWHERE ' + q(values.filter) + ' IS NULL';
        else if (values.operator === 'contains') sql += '\nWHERE ' + q(values.filter) + ' LIKE ' + literal('%' + values.value + '%');
        else sql += '\nWHERE ' + q(values.filter) + ' ' + values.operator + ' ' + literal(typed(values.value));
      }
      if (values.sort) sql += '\nORDER BY ' + q(values.sort) + ' ' + values.direction;
      model.sql = sql + ';';
      model.tab = 'sql';
      explore();
    });
}
function typed(value) {
  try {
    const parsed = JSON.parse(value);
    if (typeof parsed === 'object' && parsed !== null) return value;
    if (typeof parsed === 'number' && Number.isInteger(parsed) && !Number.isSafeInteger(parsed)) return value;
    return parsed;
  } catch {
    return value;
  }
}
function editCell() {
  if (!model.selection?.table || !model.cell || !model.description) throw Error('Open the table directly before editing a cell.');
  const names = model.result.columns;
  const target = names[model.cell.column];
  const row = model.result.rows[model.cell.row];
  const keys = model.description.columns.filter(col => col.primary_key_order).map(col => col.name);
  if (!keys.length || keys.includes(target) || currentSource().read_only || !currentSource().path) {
    throw Error('Use a non-key cell on an editable SQLite table with a primary key.');
  }
  const old = row[model.cell.column];
  if (old !== null && typeof old === 'object') throw Error('Select a scalar cell.');
  showDialog('Review cell edit','<p>' + escape(model.table.name) + ' · ' + escape(target) +
    ' · Current value ' + escape(valueText(old)) + '</p>' + input('New value','value',old === null ? '' : old,'',true) +
    select('Treat value as','type',option('same','Match current type') + option('text','Text') + option('auto','Number, Boolean, or NULL')),
    'Commit edit', async values => {
      const value = values.type === 'text' || (values.type === 'same' && typeof old === 'string') ? values.value : typed(values.value);
      const edit = {column:target,key:Object.fromEntries(keys.map(name => [name,row[names.indexOf(name)]])),old,value};
      await run('edit',{source:currentSource(),table:model.table.name,edit},'Committing the cell edit…');
      await execute(currentTable(),false);
      setStatus('Committed one cell edit.');
    });
}

function prepare() {
  const flow = model.flow;
  const items = [
    ...flow.inputs.map((entry,i) => ({caption:entry.table || 'Query result',label:entry.name,group:'input',index:i})),
    ...flow.steps.map((step,i) => ({caption:step.column || step.input || '',label:actions[step.action],group:'step',index:i}))
  ];
  const lane = items.length ? '<div class="flow-lane">' + items.map((item,i) =>
    (i ? '<span class="flow-arrow" aria-hidden="true">→</span>' : '') + '<div class="flow-step"><strong>' +
    escape(item.label) + '</strong><small>' + escape(item.caption || 'All columns') + '</small><div class="flow-tools">' +
    (item.group === 'step' ? button('‹','step-up','icon',item.index) + button('›','step-down','icon',item.index) : '') +
    button('×',item.group === 'step'?'remove-step':'remove-input','icon',item.index) + '</div></div>').join('') + '</div>' :
    empty('Add a table from the explorer or choose a source and table.');
  $('#workspace').innerHTML = title('Data preparation','Build and repeat transformations with local or connected sources.',
    button('Open workflow','load-flow') + button('Save workflow','save-flow') + button('Export','flow-export','button small outline')) +
    panel('Transformation workflow',lane,'<div class="head-actions">' + button('Add input','flow-input') +
      button('Add step','flow-step') + button('Preview','flow-preview','button small primary') + '</div>') +
    panel('Preview',grid(model.flowResult),model.flowResult ? '<span class="quiet">' +
      number(model.flowResult.rows.length) + (model.flowResult.has_more?'+':'') + ' rows</span>' : '');
}
function flowInput() {
  if (!model.sources.length) throw Error('Open a source to add an input.');
  showDialog('Add workflow input','<div class="form-grid">' +
    select('Source','source',model.sources.map(item => option(item.id,item.label,item.id===model.active)).join(''),true) +
    select('Table','table','',true) + input('Input name','name','input_' + (model.flow.inputs.length+1),'required',true) +
    '</div>','Add input',values => {
      const item = model.sources.find(source => source.id === values.source);
      const table = candidates[Number(values.table)];
      if (!table || model.flow.inputs.some(input => input.name.toLowerCase() === values.name.toLowerCase())) {
        throw Error('Choose a table and a unique input name.');
      }
      model.flow.inputs.push({name:values.name,source:item.source,table:table.name,schema:table.schema});
      model.flowResult = null;
      render();
    });
  let candidates = [];
  async function populate() {
    const id = $('#dialog-form [name="source"]').value;
    const item = model.sources.find(source => source.id === id);
    candidates = id === model.active ? model.tables : await run('tables',{source:item.source},'Reading input tables…');
    $('#dialog-form [name="table"]').innerHTML = candidates.map((table,i) => option(i,[table.schema,table.name].filter(Boolean).join('.'))).join('');
  }
  $('#dialog-form [name="source"]').addEventListener('change',() => report(populate));
  void report(populate);
}
function flowStep() {
  if (!model.flow.inputs.length) throw Error('Add at least one input first.');
  showDialog('Add a transformation',select('Operation','action',Object.entries(actions).map(([key,label]) => option(key,label)).join('')) +
    '<div id="step-fields"></div>','Add step',values => {
    const step = {...values};
    if (step.action === 'select') step.columns = step.columns.split(',').map(value => value.trim()).filter(Boolean);
    if (['filter','fill','replace'].includes(step.action)) step.value = step.action === 'replace' ? step.value : typed(step.value);
    model.flow.steps.push(step);
    model.flowResult = null;
    render();
  });
  const picker = $('#dialog-form [name="action"]');
  const fields = () => {
    const type = picker.value;
    const current = model.flowResult?.columns || model.description?.columns.map(col => col.name) || [];
    const name = input('Column name','column','','required list="flow-columns"');
    const val = input('Value','value','','',true);
    const other = select('Second input','input',model.flow.inputs.slice(1).map(item => option(item.name)).join(''));
    const fieldSets = {
      trim:name, case:name+select('Letter case','direction',option('lower','Lowercase')+option('upper','Uppercase')),
      filter:name+select('Comparison','operator',['=','!=','>','>=','<','<=','contains','is null','is not null'].map(op => option(op)).join(''))+val,
      sort:name+select('Direction','direction',option('ascending','Ascending')+option('descending','Descending')),
      deduplicate:'<p class="wide">Collapse rows that match across all columns.</p>',
      select:input('Columns, separated by commas','columns',current.join(', '),'required',true),
      rename:name+input('New name','name','','required'),
      cast:name+select('Type','type',['VARCHAR','BIGINT','DOUBLE','DECIMAL(38,10)','DATE','TIMESTAMP','BOOLEAN'].map(type => option(type)).join('')),
      fill:name+val,replace:name+input('Find text','find','','required')+val,
      aggregate:name+select('Function','operation',['COUNT','SUM','AVG','MIN','MAX'].map(op => option(op)).join(''))+
        input('Group by','group_by','','list="flow-columns"',true),
      join:other+select('Join','kind',option('inner','Inner')+option('left','Left'))+name+input('Second input key','right_key','','required'),
      append:other
    };
    $('#step-fields').innerHTML = '<div class="form-grid">' + fieldSets[type] + '</div><datalist id="flow-columns">' +
      current.map(name => option(name)).join('') + '</datalist>';
  };
  picker.addEventListener('change',fields);
  fields();
}
function pairs(object) {
  return Object.entries(object).map(([key,value]) => '<div><strong>' + escape(value) + '</strong><span>' +
    escape(key) + '</span></div>').join('');
}
function compareView() {
  const comparison = model.differences;
  let output = empty('Choose a second source and table to compare against the table in the explorer.');
  if (comparison?.kind === 'data') {
    const {left_rows,right_rows,left_only,right_only,changed,equal} = comparison.data;
    output = '<div class="metric-strip">' + pairs({'Left rows':left_rows,'Right rows':right_rows,'Left only':left_only,
      'Right only':right_only,'Changed':changed,'Equal':equal}) + '</div>';
  }
  if (comparison?.kind === 'schema') {
    const {left_only,right_only,column_changes,left_primary_key,right_primary_key,left_objects,right_objects} = comparison.data;
    output = '<div class="metric-strip">' + pairs({'Left-only columns':left_only.length,'Right-only columns':right_only.length,
      'Changed columns':column_changes.length}) + '</div><div class="panel-body">' +
      '<p>Left only · ' + escape(left_only.join(', ') || 'None') + '</p><p>Right only · ' + escape(right_only.join(', ') || 'None') +
      '</p><pre class="value-preview">' + escape(JSON.stringify({column_changes,left_primary_key,right_primary_key,
        left_objects,right_objects},null,2)) + '</pre></div>';
  }
  $('#workspace').innerHTML = title('Compare datasets',model.table ? 'Left table  /  ' + model.table.name : 'Select a left table in the explorer.',
    button('New comparison','compare-open','button small primary')) + panel('Comparison results',output);
}
function compareDialog() {
  if (!currentTable() || model.sources.length < 2) throw Error('Select a left table and open a second data source.');
  const key = model.description?.columns.filter(col => col.primary_key_order).map(col => col.name).join(', ') || '';
  showDialog('Compare tables','<p>Left table · ' + escape(model.table.name) + '</p><div class="form-grid">' +
    select('Right source','right',sourceOptions({other:true}),true) + select('Right table','table','',true) +
    select('Compare','kind',option('data','Rows by key') + option('schema','Schema')) +
    input('Key columns','keys',key,'placeholder="id or composite keys"') + '</div>',
    'Compare',async values => {
      const other = model.sources.find(item => item.id === values.right);
      const table = candidates[Number(values.table)];
      if (!table) throw Error('Choose a right table.');
      const args = {source:currentSource(),...currentTable(),
        against:{source:other.source,table:table.name,schema:table.schema}};
      if (values.kind === 'data') args.keys = values.keys.split(',').map(key => key.trim()).filter(Boolean);
      const result = await run(values.kind === 'schema'?'schema-compare':'compare',args,'Comparing tables…');
      model.differences = {kind:values.kind,data:result};
      render();
      setStatus('Comparison complete.');
    });
  let candidates = [];
  const populate = async () => {
    const id = $('#dialog-form [name="right"]').value;
    const item = model.sources.find(source => source.id === id);
    candidates = await run('tables',{source:item.source},'Reading the right source…');
    $('#dialog-form [name="table"]').innerHTML = candidates.map((table,i) => option(i,
      [table.schema,table.name].filter(Boolean).join('.'),table.name===model.table.name)).join('');
  };
  $('#dialog-form [name="right"]').addEventListener('change',() => report(populate));
  void report(populate);
}
function savedView() {
  const listing = (entries,group) => entries.map((entry,i) =>
    '<div class="history-row"><div><strong>' + escape(entry.name || entry.label) + '</strong><code>' +
    escape(entry.sql.replace(/\s+/g,' ').trim()) + '</code></div><div class="head-actions">' +
    button('Open','open-saved','button small',group+'/'+i) +
    (group==='saved'?button('Remove','remove-saved','button small ghost',i):'') + '</div></div>').join('') ||
    empty(group==='saved'?'No saved queries. Save SQL from the editor.':'No recent queries.');
  $('#workspace').innerHTML = title('Saved queries','Reuse SQL and revisit recent runs.') +
    panel('Saved',listing(model.saved,'saved')) +
    panel('History',listing(model.history,'history'),button('Clear history','clear-history'));
}
function saveQuery() {
  if (!model.sql.trim()) throw Error('Write a query before saving it.');
  showDialog('Save query',input('Name','name',model.table ? model.table.name + ' query' : 'Query','required',true),
    'Save',values => {model.saved.unshift({name:values.name,sql:model.sql,source:currentSource()});persist();setStatus('Query saved.');});
}
function exportDialog(flow = false) {
  const selection = flow ? null : useCurrentSelection();
  if (flow && !model.flow.inputs.length) throw Error('Add workflow inputs before exporting.');
  const allowed = Object.entries(formats).filter(([key]) => !flow || !['sqlite','duckdb','jdbc'].includes(key));
  showDialog(flow?'Export workflow output':'Export data',select('Destination format','format',
    allowed.map(([key,label]) => option(key,label)).join(''),true) +
    '<div id="export-fields"></div>','Export',async values => {
    const fmt = values.format;
    const stem = (flow ? 'ocoos-workflow' : (model.table?.name || 'ocoos-query')).replace(/[^\p{L}\p{N}._-]+/gu,'-');
    const table = values.table || stem || 'data';
    const options = {spreadsheet_safe:values.spreadsheet_safe==='on',null:values.null_value||'',
      title:values.title || 'Ocoos DB export',overwrite:values.overwrite==='on'};
    let result;
    if (fmt === 'jdbc') {
      const target = model.sources.find(item => item.id === values.target);
      if (!target) throw Error('Connect the destination server first.');
      const params = {...selection,target:target.source,target_table:table,target_schema:values.target_schema || undefined,append:true};
      const plan = await run('transfer',{...params,dry_run:true},'Checking destination columns…');
      if (!await api.confirm({message:'Append records to ' + plan.target_table + '?',
        detail:'Target connection ' + target.label + '. Columns ' + plan.columns.join(', ') + '.',button:'Append rows'})) return false;
      result = await run('transfer',params,'Transferring rows…');
    } else if (fmt === 'sqlite' || fmt === 'duckdb') {
      if (values.append === 'on' && fmt !== 'sqlite') throw Error('File append currently supports SQLite.');
      const output = values.append === 'on' ? await api.open('source') :
        await api.save({title:'Save database',file:stem+'.'+fmt,ext:fmt});
      if (!output) return false;
      if (values.append === 'on' && !await api.confirm({message:'Append to an existing SQLite table?',
        detail:table+' in '+pathName(output),button:'Append rows'})) return false;
      result = await run('transfer',{...selection,output,target_kind:fmt,target_table:table,append:values.append==='on'},
        'Transferring records…');
    } else {
      const output = await api.save({title:'Export data',file:stem+'.'+fmt,ext:fmt});
      if (!output) return false;
      result = await run(flow?'workflow':'export',flow ? {...model.flow,output,format:fmt,options} :
        {...selection,output,format:fmt,options},'Exporting rows…');
    }
    setStatus(number(result.rows) + ' rows written' + (result.output ? ' to ' + pathName(result.output) : '') + '.',false,result.output);
  });
  const picker = $('#dialog-form [name="format"]');
  const choices = () => {
    const fmt = picker.value;
    const table = input('Destination table','table',model.table?.name || 'data','required',true);
    if (fmt === 'jdbc') {
      $('#export-fields').innerHTML = '<div class="form-grid">' +
        select('Connection','target',sourceOptions({other:true,remote:true}),true) +
        input('Destination schema','target_schema','','placeholder="Default schema"',true) + table + '</div>';
    } else if (fmt === 'sqlite' || fmt === 'duckdb') {
      $('#export-fields').innerHTML = table + (fmt==='sqlite'?'<label class="input-check"><input type="checkbox" name="append"> Append to existing table</label>':'');
    } else {
      $('#export-fields').innerHTML = '<div class="form-grid">' +
        (['csv','tsv','txt'].includes(fmt) ? input('NULL marker','null_value','') +
         '<label class="input-check"><input type="checkbox" name="spreadsheet_safe"> Protect formula-like text</label>' : '') +
        (['docx','pdf'].includes(fmt) ? input('Document title','title','Ocoos DB export','',true) : '') +
        (fmt==='sql'?table:'') +
        '<label class="input-check wide"><input type="checkbox" name="overwrite"> Replace an existing export file</label></div>';
    }
  };
  picker.addEventListener('change',choices);
  choices();
}
async function backup() {
  const source = currentSource();
  if (!source?.path) throw Error('Select a local SQLite file for native backup.');
  showDialog('SQLite maintenance','<p>Backups capture a consistent copy of the open SQLite database.</p><div class="action-row">' +
    button('Check integrity','health') + '</div>','Save backup',async () => {
    const file = await api.save({title:'Save SQLite backup',file:'backup-'+pathName(source.path),ext:'sqlite'});
    if (!file) return false;
    const backup = await run('backup',{source,output:file},'Creating a consistent backup…');
    setStatus('Backup created. Integrity check passed.',false,backup.output);
  });
}
async function report(task) {
  try {
    await task();
  } catch (error) {
    setStatus(error.message.replace(/^Error invoking remote method '[^']+': Error: /,''),true);
  }
}
function moveStep(index, direction) {
  const into = index+direction;
  if (into < 0 || into >= model.flow.steps.length) return;
  const steps = model.flow.steps;
  [steps[index],steps[into]] = [steps[into],steps[index]];
  model.flowResult = null;
  render();
}
async function action(name,value) {
  if (name === 'close-dialog') {$('#dialog').close();return;}
  if (name === 'cancel') {if (model.task) await api.cancel(model.task);return;}
  if (name === 'reveal') {if (model.output) await api.reveal(model.output);return;}
  if (name === 'choose-jars') return;
  if (model.task) return;
  switch (name) {
    case 'navigate':
      model.view = value; render(); break;
    case 'open':
      await addLocal(await api.open('source')); break;
    case 'connect':
      connectDialog(); break;
    case 'source':
      model.view = 'explore'; await openSource(value); break;
    case 'refresh':
      if (model.active) await openSource(model.active); break;
    case 'source-options':
      sourceDialog(); break;
    case 'table':
      model.view = 'explore'; await selectTable(Number(value)); break;
    case 'tab':
      model.tab = value; explore(); break;
    case 'results-tab':
      model.resultsTab = value; model.explain = null;
      if (value === 'profile' && !model.profile) await profile(); else results(); break;
    case 'profile-full':
      await profile(true); break;
    case 'run': {
      const sql = selectedQuery().trim();
      if (!sql) throw Error('Enter a SELECT query.');
      await execute({sql}); break;
    }
    case 'format': {
      const formatted = await run('format',{sql:model.sql});
      $('#sql').value = formatted.sql; editorDisplay(); setStatus('SQL formatted.'); break;
    }
    case 'explain':
      model.explain = await run('explain',{source:currentSource(),sql:selectedQuery()},'Reading the local query plan…');
      results(); setStatus('Query plan available.'); break;
    case 'clear-explain':
      model.explain = null; results(); break;
    case 'builder':
      builder(); break;
    case 'save-query':
      saveQuery(); break;
    case 'sort-grid': {
      const column = Number(value);
      model.sort = {column,direction:model.sort?.column===column ? -model.sort.direction : 1};
      results(); break;
    }
    case 'cell': {
      const [row,column] = value.split('/').map(Number);
      model.cell = {row,column}; results(); inspector(); break;
    }
    case 'edit-cell':
      editCell(); break;
    case 'backup':
      await backup(); break;
    case 'health': {
      const result = await run('health',{source:currentSource()},'Checking SQLite integrity…');
      $('#dialog-body').querySelector('p').textContent = 'SQLite integrity · ' + result.status.join(', ');
      setStatus('Integrity check complete.'); break;
    }
    case 'export':
      exportDialog(); break;
    case 'flow-export':
      exportDialog(true); break;
    case 'flow-input':
      flowInput(); break;
    case 'flow-step':
      flowStep(); break;
    case 'step-up':
      moveStep(Number(value),-1); break;
    case 'step-down':
      moveStep(Number(value),1); break;
    case 'remove-input':
      model.flow.inputs.splice(Number(value),1); model.flowResult=null; render(); break;
    case 'remove-step':
      model.flow.steps.splice(Number(value),1); model.flowResult=null; render(); break;
    case 'flow-preview':
      model.flowResult = await run('workflow',model.flow,'Running the workflow…');
      render(); setStatus(number(model.flowResult.rows.length)+' rows in preview.'); break;
    case 'save-flow': {
      if (!model.flow.inputs.length) throw Error('Add workflow inputs before saving.');
      const file = await api.save({title:'Save reusable workflow',file:'workflow.ocoos.json',ext:'json'});
      if (file) { await api.writeFlow({file,recipe:model.flow}); setStatus('Workflow saved.',false,file); }
      break;
    }
    case 'load-flow': {
      const file = await api.open('recipe');
      if (!file) break;
      const recipe = await api.readFlow(file);
      if (!Array.isArray(recipe.inputs) || !Array.isArray(recipe.steps) ||
          recipe.inputs.some(item => !item || !item.source || typeof item.name!=='string')) throw Error('Choose a valid Ocoos workflow file.');
      model.flow = {inputs:recipe.inputs,steps:recipe.steps}; model.flowResult=null; render();
      setStatus('Workflow loaded. Review its inputs before previewing.'); break;
    }
    case 'compare-open':
      compareDialog(); break;
    case 'open-saved': {
      const [key,index] = value.split('/');
      const entry = model[key][Number(index)];
      if (entry.source?.path && entry.source.path !== currentSource()?.path) {
        const existing = model.sources.find(item => item.source.path===entry.source.path);
        if (existing) await openSource(existing.id,false);
        else await addLocal(entry.source.path,entry.source);
      }
      model.sql = entry.sql; model.view='explore'; model.tab='sql'; render(); break;
    }
    case 'remove-saved':
      model.saved.splice(Number(value),1); persist(); savedView(); break;
    case 'clear-history':
      if (await api.confirm({message:'Clear local query history?',detail:'Saved queries remain available.',button:'Clear history'})) {
        model.history=[]; persist(); savedView();
      } break;
  }
}
document.addEventListener('click',event => {
  const target = event.target.closest('[data-action]');
  if (target) void report(() => action(target.dataset.action,target.dataset.value));
});
document.addEventListener('keydown',event => {
  if ((event.metaKey || event.ctrlKey) && event.key === 'Enter' && model.view==='explore' && !$('#dialog').open) {
    event.preventDefault(); void report(() => action('run'));
  }
});
$('#table-filter').addEventListener('input', renderTree);
void report(async () => {
  const info = await api.ready();
  model.platform = info.platform;
  model.sources = info.state.sources;
  model.saved = info.state.saved;
  model.history = info.state.history;
  let sample = model.sources.find(item => item.source.path === info.demoPath);
  if (!sample) {
    sample = {id:crypto.randomUUID(),label:'Ocoos sample',source:{path:info.demoPath,kind:'sqlite'}};
    model.sources.unshift(sample);
    persist();
  }
  await openSource(sample.id,false);
  const index = model.tables.findIndex(table => table.name==='roster');
  if (index >= 0) await selectTable(index);
});
