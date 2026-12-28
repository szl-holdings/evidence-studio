const statusText = document.querySelector('#status');
const refresh = document.querySelector('#refresh');
const time = value => new Date(value).toISOString().replace('T', ' ').slice(0, 16) + ' UTC';
let last;
let etag;

function el(tag, content, cls) {
  const node = document.createElement(tag);
  node.textContent = content;
  if (cls) node.className = cls;
  return node;
}

function link(value, title) {
  try {
    const url = new URL(value);
    if (url.protocol === 'https:' && !url.username && !url.password) {
      const a = el('a', title);
      a.href = url.href;
      a.target = '_blank';
      a.rel = 'noreferrer';
      return a;
    }
  } catch { /* No usable evidence link. */ }
  return el('span', 'Evidence link unavailable', 'asof');
}

function show(data) {
  if (data.schema_version !== 'szl.observatory.snapshot/v1' ||
      !Array.isArray(data.metrics) || !Array.isArray(data.provenance)) throw Error();
  const cards = data.metrics.map(m => {
    const absent = m.status === 'unavailable';
    if (!['observed', 'estimated', 'unavailable'].includes(m.status) ||
        (absent ? m.value !== null : !Number.isFinite(m.value))) throw Error();
    const card = el('article', '', 'card');
    card.dataset.state = m.status;
    const value = el('p', absent ? 'Unavailable' : m.value.toLocaleString(), 'value');
    if (!absent) value.append(el('span', ' ' + m.unit));
    card.append(el('p', m.source + ' · ' + m.status, 'source'),
                el('h2', m.name.replaceAll('_', ' ')), value,
                el('p', 'As of ' + time(m.observed_at), 'asof'));
    if (m.window_start && m.window_end)
      card.append(el('p', time(m.window_start) + ' – ' + time(m.window_end), 'asof'));
    if (m.note) card.append(el('p', m.note, 'note'));
    card.append(link(m.evidence_url, 'View evidence ↗'));
    return card;
  });
  const sources = data.provenance.map(url => {
    const item = el('li', '');
    item.append(link(url, url));
    return item;
  });
  const label = (data.preview ? 'Preview · ' : 'Snapshot · ') + time(data.generated_at);
  document.querySelector('#cards').replaceChildren(...(cards.length ? cards : [el('p', 'No metrics reported')]));
  document.querySelector('#provenance').replaceChildren(...sources);
  return label;
}

async function load() {
  if (refresh.disabled) return;
  refresh.disabled = true;
  const stop = new AbortController();
  const timer = setTimeout(() => stop.abort(), 10000);
  try {
    const r = await fetch('/api/v1/snapshot', {cache:'no-store', signal:stop.signal,
      headers:etag ? {'If-None-Match':etag} : {}});
    if (r.status !== 304 || !last || !etag) {
      if (!r.ok) throw Error();
      last = show(await r.json());
      etag = r.headers.get('ETag');
    }
    statusText.textContent = last;
    statusText.dataset.alert = 'false';
  } catch {
    statusText.textContent = last ? 'Refresh failed · Stale · ' + last : 'Snapshot unavailable. Try refreshing.';
    statusText.dataset.alert = 'true';
  } finally {
    clearTimeout(timer);
    refresh.disabled = false;
  }
}
refresh.addEventListener('click', load);
load();
