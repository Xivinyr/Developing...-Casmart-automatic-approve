import assert from 'node:assert/strict';
import test from 'node:test';
import { PassThrough } from 'node:stream';
import { createTaskInput } from './task_input.mjs';

function fixture(gui = true) {
  const input = new PassThrough();
  const output = new PassThrough();
  let text = '';
  output.on('data', data => { text += data; });
  const task = createTaskInput({ input, output, gui });
  return { input, task, event: () => JSON.parse(text.trim().split('\n').at(-1).replace('@@CASMART_GUI@@', '')) };
}

test('GUI commands match request ids; buffered duplicate cannot become next action', async () => {
  const f = fixture();
  const capture = f.task.question('下载');
  const first = f.event();
  f.input.write(JSON.stringify({ id: 'stale', value: 'q' }) + '\n');
  f.input.write(JSON.stringify({ id: first.id, value: 'c' }) + '\n');
  f.input.write(JSON.stringify({ id: first.id, value: 'q' }) + '\n');
  assert.equal(await capture, 'c');
  const invoice = f.task.question('文件夹', { kind: 'invoice_folder' });
  const second = f.event();
  f.input.write(JSON.stringify({ id: second.id, value: 'C:/发票/PDF 文件' }) + '\n');
  assert.equal(await invoice, 'C:/发票/PDF 文件');
  f.task.close();
});

test('EOF and abort unblock an idle GUI task', async () => {
  const f = fixture();
  const answer = f.task.question('下载');
  f.input.end();
  assert.equal(await answer, 'q');
  const g = fixture();
  const closing = new AbortController();
  const waiting = g.task.question('下载', { signal: closing.signal });
  closing.abort();
  assert.equal(await waiting, 'q');
});

test('standalone CLI still accepts c, p, folder and q', async () => {
  const f = fixture(false);
  const first = f.task.question('复制后输入 c：');
  f.input.write('c\np\nC:/PDF 文件\nq\n');
  assert.equal(await first, 'c');
  assert.equal(await f.task.question('补齐：'), 'p');
  assert.equal(await f.task.question('路径：', { kind: 'invoice_folder' }), 'C:/PDF 文件');
  assert.equal(await f.task.question('退出：'), 'q');
  f.task.close();
});
