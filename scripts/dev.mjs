import { spawn } from 'node:child_process'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const py = path.join(root, 'backend/.venv/bin/python')
if (!fs.existsSync(py)) {
  console.error('未找到 backend/.venv，请先运行: npm run setup')
  process.exit(1)
}

const procs = [
  ['backend', [py, '-m', 'uvicorn', 'app.main:app', '--app-dir', 'backend', '--host', '127.0.0.1', '--port', '8787', '--reload', '--reload-dir', 'backend'], root],
  ['frontend', ['npm', '--prefix', 'frontend', 'run', 'dev'], root],
].map(([name, args, cwd]) => {
  // Vite 在 stdin 结束时会退出（setupSIGTERMListener 绑定 stdin end）；
  // CI=true 禁用该监听与 CLI 快捷键，保证非 TTY/后台场景稳定运行（R-88）
  const env = name === 'frontend' ? { ...process.env, CI: 'true' } : process.env
  const p = spawn(args[0], args.slice(1), { cwd, stdio: 'inherit', env })
  p.on('exit', code => { if (code) console.log(`[${name}] exited with ${code}`) })
  return p
})

const stop = () => { for (const p of procs) p.kill('SIGINT'); process.exit(0) }
process.on('SIGINT', stop)
process.on('SIGTERM', stop)
