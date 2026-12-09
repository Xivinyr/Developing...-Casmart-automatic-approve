// 飞书电子表格入口：手动登录、复制选区，只下载与分类附件。
import { runAuthorized } from './attachment_task.mjs';
await runAuthorized({ provider: 'feishu' });
