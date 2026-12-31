// TGZR's own pages. They only draw what window.draw(view) gives (desktop_rust/window.py) and
// report what the user does. Texts are always set as text: some come from orgs.
const send = (what, more = {}) => window.__TAURI_INTERNALS__.invoke('panel', { data: { do: what, ...more } });

function el(tag, props = {}, ...children) {
  const { dataset, ...rest } = props;
  const e = Object.assign(document.createElement(tag), rest);
  Object.assign(e.dataset, dataset ?? {});
  e.append(...children.filter((c) => c != null));
  return e;
}
const button = (text, onclick, className = '', title = '') => el('button', { type: 'button', textContent: text, onclick, className, title });

// Draws a part again only when what it shows changed: a click or a typed text is never lost to a redraw.
const drawn = new Map();
function part(name, value, draw) {
  const now = JSON.stringify(value ?? null);
  if (drawn.get(name) === now) return;
  drawn.set(name, now);
  draw(value);
}

// -- the rail ---------------------------------------------------------------------------

function closeMenu() { document.getElementById('menu')?.remove(); }
addEventListener('click', closeMenu);
addEventListener('blur', closeMenu);
addEventListener('contextmenu', (e) => { if (!e.target.closest('input, .manage')) e.preventDefault(); });

function orgButton(item) {
  const b = el('button', { type: 'button', className: 'org' + (item.selected ? ' selected' : ''), title: `${item.name}\n${item.org}\n(middle-click: pop out)` },
    el('span', { textContent: item.name }), item.suffix ? el('span', { className: 'suffix', textContent: item.suffix }) : null);
  const popOut = () => send('pop_out', { org: item.org });
  b.onclick = () => send('select', { org: item.org });
  b.onmousedown = (e) => { if (e.button === 1) e.preventDefault(); };
  b.onauxclick = (e) => { if (e.button === 1) popOut(); };
  b.oncontextmenu = (e) => {
    closeMenu();
    const menu = button('Pop out', popOut);
    menu.id = 'menu';
    menu.style.left = `${Math.min(e.clientX, 40)}px`;
    menu.style.top = `${Math.min(e.clientY, innerHeight - 40)}px`;
    document.getElementById('rail').append(menu);
  };
  return b;
}

function drawMain(v) {
  if (!document.getElementById('rail')) {
    document.body.replaceChildren(
      el('nav', { id: 'rail' }, el('div', { id: 'orgs' }),
        button('+', () => send('add_org'), '', 'Add an org'),
        button('⚙ Manage', () => send('manage'), 'manage-button', 'Manage'),
        button('Hide', () => send('toggle_rail'), '', 'Hide the org rail (the tray menu shows it again)'),
        button('Quit', () => send('confirm_quit'), '', "Quit TGZR: closes every org (like the tray's Quit)")),
      el('main', { id: 'body' }));
  }
  document.getElementById('rail').hidden = !v.rail;
  part('rail', v.orgs, (orgs) => document.getElementById('orgs').replaceChildren(...orgs.map(orgButton)));
  document.querySelector('.manage-button').classList.toggle('selected', !!v.manage);
  if (v.manage) drawManage(v.manage);
  else drawStatus(v.status);
}

// -- an org that is starting, stopped, waiting for its sign-in ------------------------------

function drawStatus(status) {
  const body = document.getElementById('body');
  part('body', status ?? {}, (s) => {
    body.replaceChildren(el('div', { className: 'status' }, el('div', { textContent: s.text ?? '' }),
      s.button ? button(s.button, () => send('restart', { org: s.org }), 'main') : null));
  });
}

// -- Manage -----------------------------------------------------------------------------------

const act = (action, args = {}) => send('manage_action', { action, args });
const empty = (text) => el('div', { className: 'empty', textContent: text });
const rows = (list, one, nothing) => (list.length ? list.map(one) : [empty(nothing)]);
const table = (heads, lines, className = '') => el('div', { className: 'scroll' }, el('table', { className },
  el('tr', {}, ...heads.map((h) => el('th', { textContent: h }))),
  ...lines.map((cells) => el('tr', {}, ...cells.map((c) => (c instanceof Node ? el('td', {}, c) : el('td', { textContent: c })))))));

function lineForm(placeholder, text, onsubmit) {
  const input = el('input', { placeholder, spellcheck: false });
  const f = el('form', { className: 'form' }, input, el('button', { className: 'main', textContent: text }));
  f.onsubmit = (e) => { e.preventDefault(); if (input.value.trim()) { onsubmit(input.value.trim()); input.value = ''; } };
  return f;
}

const TABS = {
  connections: (box) => {
    const list = el('div', { className: 'rows' });
    box.append(list, lineForm('Org URL (https://…)', 'Add an org', (url) => act('add_org', { url })));
    return (m) => part('orgs', m.orgs, (orgs) => list.replaceChildren(...rows(orgs, (o) => el('div', { className: 'row' },
      el('span', { textContent: o.text }),
      button('Sign in', () => act('sign_in', { org: o.org }), 'quiet'),
      button('Sign out', () => act('sign_out', { org: o.org }), 'quiet'),
      button('Remove', () => act('remove_org', { org: o.org }), 'quiet danger')), 'No org yet: add one with its URL.')));
  },
  environments: (box) => {
    const list = el('div');
    box.append(list, el('div', { className: 'form' }, button('Refresh', () => act('refresh')),
      button('Clean up', () => act('clean_up'), '', 'Remove the environments nothing uses any more')));
    return (m) => part('environments', m.environments, (envs) => list.replaceChildren(envs.length
      ? table(['Hash', 'Status', 'Size', 'Last used', 'Flags', ''], envs.map((e) => [...e.cells, e.cells[4].includes('pinned')
        ? button('Unpin', () => act('unpin', { lock_hash: e.hash }), 'quiet')
        : button('Pin', () => act('pin', { lock_hash: e.hash }), 'quiet')]))
      : empty('No environment yet.')));
  },
  publishers: (box) => {
    const about = el('p'), note = el('p'), choice = el('select'), accepted = el('div'), approvals = el('div', { className: 'rows' });
    box.append(about, el('h2', { textContent: 'Managing org' }),
      el('div', { className: 'form' }, choice, button('Use', () => act('set_managed_by', { org: choice.value }), 'main')), el('br'), note,
      el('h2', { textContent: 'Accepted by the managing org' }), accepted,
      el('h2', { textContent: 'Approved on this computer (used when it has no managing org)' }), approvals,
      lineForm('Package index URL (https://…/simple)', 'Approve an index', (url) => act('approve_index', { url })));
    return (m) => {
      about.textContent = m.publishers_note;
      part('policy', m.policy, (p) => {
        note.textContent = p.note ?? '';
        choice.replaceChildren(...(p.choices ?? []).map((c) => el('option', { value: c.org, textContent: c.text })));
        choice.value = p.managed_by ?? '';
        accepted.replaceChildren(p.accepted?.length ? table(['Publisher', 'Index'], p.accepted, 'plain') : empty('None.'));
        approvals.replaceChildren(...rows(p.approvals ?? [], (a) => el('div', { className: 'row' }, el('span', { textContent: a.text }),
          button('Remove', () => act('revoke_index', { url: a.url }), 'quiet danger')), 'None.'));
      });
    };
  },
  agent: (box) => {
    const url = el('p'), list = el('div');
    box.append(url, list);
    return (m) => {
      url.textContent = `Agent: ${m.agent_url}`;
      part('clients', m.clients, (clients) => list.replaceChildren(clients.length
        ? table(['Org', 'State', 'Memory', 'Badge', 'UI environment', 'Message'], clients, 'plain') : empty('No org client.')));
    };
  },
  settings: (box) => {
    const field = (max, step = 1) => el('input', { type: 'number', min: 0, max, step });
    const warm = field(20), idle = field(1440, 'any'), memory = field(65536, 'any');
    const line = (text, input, unit) => [el('label', { textContent: text }), input, el('span', { textContent: unit })];
    const f = el('form', {}, el('div', { className: 'settings' }, ...line('Warm clients', warm, ''), ...line('Idle timeout', idle, 'minutes'),
      ...line('Warm clients memory', memory, 'MB')), el('div', { className: 'form' }, el('button', { className: 'main', textContent: 'Save' })));
    f.onsubmit = (e) => { e.preventDefault(); act('save_settings', { warm_clients: +warm.value, idle_minutes: +idle.value, warm_memory_mb: +memory.value }); };
    box.append(f);
    return (m) => part('settings', m.settings, (s) => {
      [warm.value, idle.value, memory.value] = [s.warm_clients ?? '', s.idle_minutes ?? '', s.warm_memory_mb ?? ''];
    });
  },
};

let manage = null; // the open tab: its name, its header, what draws it
function drawManage(m) {
  const body = document.getElementById('body');
  if (!manage || manage.tab !== m.tab || !body.querySelector('.manage')) {
    for (const name of ['body', 'orgs', 'environments', 'policy', 'clients', 'settings']) drawn.delete(name);
    const agent = el('small'), reload = el('small', { className: 'reload' }), box = el('section');
    body.replaceChildren(el('div', { className: 'manage' }, el('h1', {}, 'Manage', agent, reload),
      el('div', { className: 'tabs' }, ...m.tabs.map((t) => button(t, () => act('tab', { tab: t }), t === m.tab ? 'selected' : ''))), box));
    manage = { tab: m.tab, agent, reload, draw: TABS[m.tab](box) };
  }
  manage.agent.textContent = m.agent;
  manage.reload.textContent = m.reload_note;
  manage.draw(m);
}

// -- small windows ------------------------------------------------------------------------------

function drawDialog(v) {
  const no = v.yes ? button('Cancel', () => send('answer', { yes: false })) : null;
  const yes = button(v.yes || 'OK', () => send('answer', { yes: true }), v.yes ? '' : 'main');
  document.body.replaceChildren(el('div', { className: 'dialog' }, el('div', { className: 'text', textContent: v.text }),
    v.detail ? el('div', { className: 'detail', textContent: v.detail }) : null, el('div', { className: 'buttons' }, yes, no)));
  (no ?? yes).focus(); // Enter never says yes by itself
  onkeydown = (e) => { if (e.key === 'Escape') send('answer', { yes: false }); };
}

function drawClosing(v) {
  document.body.replaceChildren(el('div', { className: 'dialog' }, el('strong', { textContent: v.title }),
    el('div', { className: 'text', textContent: v.lines.join('\n') }), el('div', { className: 'buttons' }, button(v.button, () => send('close_now'), '', v.hint))));
}

const KINDS = {
  main: drawMain,
  popout: (v) => {
    if (!document.getElementById('body')) document.body.replaceChildren(el('main', { id: 'body' }));
    drawStatus(v.status);
  },
  dialog: (v) => part('dialog', v, drawDialog),
  closing: (v) => part('closing', v, drawClosing),
};
window.draw = (view) => KINDS[view.kind](view);
send('ready');
