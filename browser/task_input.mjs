// GUI 使用逐行 JSON 请求；独立命令行仍保留原来的输入方式。
import { createInterface } from 'node:readline';
import { randomUUID } from 'node:crypto';

export function createTaskInput({ input = process.stdin, output = process.stdout,
  gui = process.env.CASMART_DESKTOP === '1', onClose = () => {} } = {}) {
  const rl = createInterface({ input, terminal: false });
  const lines = rl[Symbol.asyncIterator]();
  rl.on('close', onClose);
  return {
    gui,
    async question(message, { signal, kind = 'attachment_command' } = {}) {
      if (signal?.aborted) return 'q';
      const id = randomUUID();
      output.write(gui ? '@@CASMART_GUI@@' + JSON.stringify({ id, kind, message }) + '\n' : message);
      const abort = () => rl.close();
      signal?.addEventListener('abort', abort, { once: true });
      try {
        while (!signal?.aborted) {
          const next = await lines.next();
          if (next.done) return kind === 'attachment_command' ? 'q' : '';
          if (!gui) return next.value;
          try {
            const answer = JSON.parse(next.value);
            if (answer.id === id && typeof answer.value === 'string') return answer.value;
          } catch { /* 忽略无效回复和上一轮按钮的重复回复。 */ }
        }
        return kind === 'attachment_command' ? 'q' : '';
      } finally {
        signal?.removeEventListener('abort', abort);
      }
    },
    close() { rl.close(); },
  };
}
