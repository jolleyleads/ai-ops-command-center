'use strict';
const get = id => document.getElementById(id);
const api = '/api/operator/projects';
let csrf = '', current = null, savedNotes = '', busy = false;
const note = get('notes-text'), feedback = get('status');
async function request(url, method = 'GET', payload) {
  const headers = {};
  if (method !== 'GET') headers['X-CSRF-Token'] = csrf;
  const form = payload instanceof FormData;
  if (payload && !form) headers['Content-Type'] = 'application/json';
  const res = await fetch(url, {method, headers, credentials:'same-origin', cache:'no-store',
    body: payload ? (form ? payload : JSON.stringify(payload)) : undefined});
  const response = await res.json();
  if (!res.ok) throw new Error(response.error || 'Could not complete that action.');
  return response;
}
function node(tag, text) {
  const el = document.createElement(tag);
  if (text) el.textContent = text;
  return el;
}
function run(action) {
  if (busy) return;
  busy = true;
  get('workspace').setAttribute('aria-busy','true');
  feedback.textContent = '';
  action().catch(error => { feedback.textContent = error.message; }).finally(() => {
    busy = false;
    get('workspace').removeAttribute('aria-busy');
  });
}
function maySwitch() {
  return note.value === savedNotes || window.confirm('Switch projects without saving these notes?');
}
async function index() {
  const data = await request(api);
  csrf = data.csrf_token;
  const list = get('project-list');
  list.replaceChildren();
  for (const project of data.projects) {
    const row = node('li'), button = node('button',project.title);
    button.type = 'button';
    button.dataset.id = project.id;
    button.addEventListener('click', () => {
      if (busy || current === project.id || !maySwitch()) return;
      run(() => openProject(project.id));
    });
    row.append(button);
    list.append(row);
  }
  if (!data.projects.length) list.append(node('li','No projects yet.'));
  return data.projects;
}
function renderItems(project) {
  const folders = project.items.filter(i => i.kind === 'folder');
  const files = project.items.filter(i => i.kind === 'file');
  const container = get('items'), select = get('folder-target'), previous = select.value;
  container.replaceChildren();
  select.replaceChildren(new Option('Project (no folder)', ''));
  function fileList(subset) {
    if (!subset.length) return node('p','No files here yet.');
    const list = node('ul');
    list.className = 'file-list';
    for (const file of subset) {
      const row = node('li'), link = node('a',file.name);
      link.href = api + '/' + project.id + '/files/' + file.id;
      row.append(link, document.createTextNode(' · ' + Math.max(1, Math.ceil(file.size/1024)) + ' KB'));
      list.append(row);
    }
    return list;
  }
  for (const folder of folders) {
    select.add(new Option(folder.name, folder.id));
    const card = node('details');
    card.className='folder-card';
    card.append(node('summary', folder.name), fileList(files.filter(f => f.folder_id === folder.id)));
    container.append(card);
  }
  if ([...select.options].some(o => o.value === previous)) select.value = previous;
  container.append(fileList(files.filter(f => !f.folder_id)));
}
async function openProject(id) {
  const data = await request(api + '/' + id);
  current = data.id;
  get('project-title').textContent = data.title;
  note.value = savedNotes = data.notes;
  get('folder').reset();
  get('upload').reset();
  get('project').hidden = false;
  for (const button of get('project-list').querySelectorAll('button')) {
    if (button.dataset.id === current) button.setAttribute('aria-current','true');
    else button.removeAttribute('aria-current');
  }
  renderItems(data);
  get('project-title').focus();
}
function onSubmit(id, fn) {
  get(id).addEventListener('submit', event => {event.preventDefault();run(fn);});
}
onSubmit('create',async () => {
  if (!maySwitch()) return;
  const created = await request(api,'POST',{title:get('title').value});
  get('create').reset();
  await index();
  await openProject(created.id);
  feedback.textContent='Project created.';
});
onSubmit('notes',async () => {
  const snapshot = note.value;
  await request(api + '/' + current,'PUT',{notes:snapshot});
  savedNotes = snapshot;
  feedback.textContent='Notes saved.';
});
onSubmit('folder',async () => {
  await request(api + '/' + current + '/items','POST',{name:get('folder-name').value});
  get('folder').reset();
  renderItems(await request(api + '/' + current));
  feedback.textContent='Folder created.';
});
onSubmit('upload',async () => {
  const file = get('file').files[0];
  if (!file || file.size > 5*1024*1024) throw new Error('Choose a file up to 5 MB.');
  const form = new FormData();
  form.append('file',file);
  form.append('folder_id',get('folder-target').value);
  await request(api + '/' + current + '/items','POST',form);
  get('file').value='';
  renderItems(await request(api + '/' + current));
  feedback.textContent='File uploaded.';
});
run(async () => {
  feedback.textContent='Loading projects…';
  const projects = await index();
  get('workspace').hidden = false;
  if (projects.length) await openProject(projects[0].id);
  feedback.textContent='';
});