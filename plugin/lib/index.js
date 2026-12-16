import fs from 'node:fs'
import path from 'node:path'
import { spawn } from 'node:child_process'
import { fileURLToPath } from 'node:url'

export const name = 'local-handwriting'

const HERE = path.dirname(path.dirname(fileURLToPath(import.meta.url)))
const FONT_DIR = path.join(HERE, 'fonts')
const PREVIEW_DIR = path.join(HERE, 'assets/previews')
const SKILL = '/root/.dsh/skills/handwriting'
const PY = path.join(SKILL, '.venv/bin/python')
const PIPELINE = path.join(HERE, 'lib/pipeline.py')
const OUT_ROOT = '/sdcard/Download/DSH-Go/手写稿'
const SEARCH = 'https://www.zhaozi.cn/search/?keyword='

// 找字网那几款手写体：放哪个文件进来就用哪个，没放就在列表里标出来。
const CATALOG = [
  { id: 'liguofu', label: '李国夫手写体', file: '李国夫手写体.ttf', builtin: true },
  { id: 'chillzhuo', label: '清松手写体', file: '清松手写体.ttf' },
  { id: 'jason8', label: '清松手写 8', file: '清松手写8.ttf' },
  { id: 'jason9', label: '清松手写 9', file: '清松手写9.ttf' },
  { id: 'lanti', label: '懒体手写体', file: '懒体手写体.ttf', url: 'https://www.zhaozi.cn/html/fonts/china/qita/2022-08-09/31418.html' },
  { id: 'wenfeng', label: '钟齐山文丰手写体', file: '钟齐山文丰手写体.ttf', url: 'https://www.zhaozi.cn/html/fonts/china/zhongqi/2016-01-20/22791.html' },
  { id: 'duomi', label: '多米手写体', file: '多米手写体.ttf', url: SEARCH + encodeURIComponent('多米手写体') },
  { id: 'zhuiguang', label: '上首追光手写体', file: '上首追光手写体.ttf', url: SEARCH + encodeURIComponent('上首追光手写体') },
  { id: 'hongzhi', label: '上首鸿志手写体', file: '上首鸿志手写体.ttf', url: SEARCH + encodeURIComponent('上首鸿志手写体') },
  { id: 'yingfeng', label: '上首迎风手写体', file: '上首迎风手写体.ttf', url: SEARCH + encodeURIComponent('上首迎风手写体') },
  { id: 'manyu', label: 'Aa漫语手写体', file: 'Aa漫语手写体.ttf', url: SEARCH + encodeURIComponent('Aa漫语手写体') },
]

const WEIGHTS = [
  { label: '细', value: 'thin' },
  { label: '标准', value: 'normal' },
  { label: '粗', value: 'thick' },
]

const FORMATS = [
  { label: '照片', value: 'png' },
  { label: 'PDF', value: 'pdf' },
  { label: '照片+PDF', value: 'both' },
]

const state = new Map()
const jobs = new Map()
const job = (id) => jobs.get(id) ?? {}
function parseDraft(raw) {
  const lines = String(raw ?? '').replace(/\r/g, '').split('\n')
  let cls = ''
  let name = ''
  let sid = ''
  let start = 0
  for (let i = 0; i < lines.length && i < 3; i++) {
    const line = lines[i].trim()
    if (!line) continue
    const m = line.match(/^([A-Za-z0-9]{4,12})\s+([^\s0-9]{2,6})\s+([A-Za-z0-9]{4,16})$/)
    if (m) {
      cls = m[1]
      name = m[2]
      sid = m[3]
      start = i + 1
    }
    break
  }
  return { cls, name, sid, text: lines.slice(start).join('\n').trim() }
}

const drafts = (id) =>
  state.get(id) ?? { cls: '', name: '', sid: '', text: '', paperPath: '', fontId: 'liguofu', format: 'pdf', weight: 'thin', capture: 'scan', out: '' }

function installedFonts() {
  let files = []
  try {
    files = fs.readdirSync(FONT_DIR).filter((f) => /\.(ttf|otf|ttc)$/i.test(f))
  } catch {
    files = []
  }
  const list = []
  const used = new Set()
  for (const item of CATALOG) {
    const hit = item.builtin ? files.find((f) => f.startsWith('李国夫')) : files.find((f) => f === item.file)
    if (hit) used.add(hit)
    list.push({ ...item, file: hit ? path.join(FONT_DIR, hit) : '', ready: Boolean(hit) })
  }
  for (const f of files) {
    if (used.has(f)) continue
    list.push({
      id: 'x' + f.replace(/\.[^.]+$/, '').replace(/[^A-Za-z0-9一-龥]/g, ''),
      label: f.replace(/\.[^.]+$/, ''),
      file: path.join(FONT_DIR, f),
      ready: true,
    })
  }
  return list
}

const previewOf = (id) => path.join(PREVIEW_DIR, `${id}.png`)

function buildPreviews() {
  fs.mkdirSync(PREVIEW_DIR, { recursive: true })
  for (const font of installedFonts()) {
    if (!font.ready || fs.existsSync(previewOf(font.id))) continue
    const child = spawn(PY, [path.join(HERE, 'lib/preview.py'), font.file, previewOf(font.id), font.label], {
      stdio: 'ignore',
      detached: true,
    })
    child.on('error', () => {})
    child.unref()
  }
}

function prune(dir, keep) {
  try {
    const files = fs.readdirSync(dir)
      .map((f) => ({ f, t: fs.statSync(path.join(dir, f)).mtimeMs }))
      .sort((a, b) => b.t - a.t)
    for (const item of files.slice(keep)) fs.rmSync(path.join(dir, item.f), { force: true })
  } catch {}
}

function runPipeline(args) {
  return new Promise((resolve) => {
    const child = spawn(PY, [PIPELINE, ...args], { stdio: ['ignore', 'pipe', 'pipe'] })
    let out = ''
    let err = ''
    child.stdout.on('data', (c) => { out += c })
    child.stderr.on('data', (c) => { err += c })
    child.on('close', (code) => {
      if (code !== 0) return resolve({ ok: false, error: err.split('\n').filter(Boolean).pop() || '渲染失败' })
      try {
        resolve({ ok: true, result: JSON.parse(out.trim().split('\n').pop()) })
      } catch {
        resolve({ ok: false, error: '结果解析失败' })
      }
    })
    child.on('error', () => resolve({ ok: false, error: '找不到渲染环境' }))
  })
}

export function apply(ctx) {
  ctx.inject(['dshGo'], (ctx) => {
    buildPreviews()

    ctx.dshGo.on('writer', () => ({ open: 'panel:handwrite' }))

    ctx.dshGo.on('grab', (scope) => {
      const draft = String(scope.draft ?? '').trim()
      if (!draft) return { toast: '输入框是空的：先把正文粘进去' }
      const prev = drafts(scope.sessionId)
      const parsed = parseDraft(draft)
      state.set(scope.sessionId, {
        ...prev,
        cls: parsed.cls || prev.cls,
        name: parsed.name || prev.name,
        sid: parsed.sid || prev.sid,
        text: parsed.text || draft,
        buffer: parsed.text || draft,
      })
      return [{ toast: `已带入 ${draft.length} 字` }, { open: 'panel:handwrite' }]
    })

    ctx.dshGo.panel('handwrite', {
      view: (scope, caps) => {
        const d = drafts(scope.sessionId)
        const fonts = installedFonts()
        const cur = fonts.find((f) => f.id === d.fontId) || fonts[0]
        const chars = d.text.trim().length
        const children = [
          {
            type: 'callout',
            tone: 'info',
            text: '用法：把正文粘到对话输入框（第一行可写成「班级 姓名 学号」），点输入框上方的「带入手写」，再回来选字体和格式生成。纸张照片会自动扶正；字底浮在横线上方 8px，不压线。逐行贴合细则（行首贴线左端、写不下换行、标点禁则）见 handwriting 技能的 references/answer-sheet-photo.md。',
          },
          {
            type: 'keyValue',
            items: [
              ['班级', d.cls || '未填'],
              ['姓名', d.name || '未填'],
              ['学号', d.sid || '未填'],
              ['正文', chars ? `${chars} 字` : '未带入'],
              ['笔画', { thin: '细', normal: '标准', thick: '粗' }[d.weight] || '细'],
              ['纸张', d.paperPath ? '已上传照片' : '重邮信纸'],
              ['上次输出', d.out ? path.basename(d.out) : '还没生成'],
            ],
          },
          {
            type: 'options',
            id: 'fontSel',
            selected: [d.fontId],
            options: fonts.filter((f) => f.ready).slice(0, 8).map((f) => ({ label: f.label, value: f.id })),
          },
          { type: 'text', text: '笔画粗细', style: { size: 'caption' } },
          { type: 'options', id: 'weightSel', selected: [d.weight], options: WEIGHTS },
          { type: 'text', text: '输出格式', style: { size: 'caption' } },
          { type: 'options', id: 'fmtSel', selected: [d.format], options: FORMATS },
          { type: 'text', text: '拍摄风格', style: { size: 'caption' } },
          {
            type: 'options',
            id: 'capSel',
            selected: [d.capture || 'scan'],
            options: [
              { label: '扫描平铺', value: 'scan' },
              { label: '宿舍实拍', value: 'photo' },
            ],
          },
          {
            type: 'actions',
            items: [
              { label: '生成手写稿', action: 'generate', style: 'primary' },
              { label: '查看结果', action: 'check' },
              { label: '清空内容', action: 'reset' },
            ],
          },
        ]

        if (d.check && !d.check.ok) {
          children.push({
            type: 'callout',
            tone: 'warn',
            text: `上次自检发现 ${d.check.issues.length} 条问题：${d.check.issues.slice(0, 3).join('；')}`,
          })
        }

        if (cur && fs.existsSync(previewOf(cur.id))) {
          children.push({ type: 'text', text: '当前字体笔迹', style: { size: 'caption' } })
          children.push({ type: 'image', src: `asset:previews/${cur.id}.png`, alt: cur.label, aspect: 3.6 })
        }

        const ready = fonts.filter((f) => f.ready && fs.existsSync(previewOf(f.id)))
        if (ready.length > 1) {
          children.push({ type: 'text', text: '各字体笔迹对照', style: { size: 'caption' } })
          children.push({
            type: 'gallery',
            items: ready.map((f) => ({ src: `asset:previews/${f.id}.png`, caption: f.label })),
          })
        }

        const canPick = Array.isArray(caps.features) && caps.features.includes('files')
        if (canPick) {
          children.push({
            type: 'actions',
            items: [
              { label: d.paperPath ? '换纸张照片' : '上传纸张照片', action: 'paper' },
              { label: '用内置纸', action: 'clearPaper' },
              { label: '导入字体文件', action: 'font' },
            ],
          })
        } else {
          children.push({ type: 'callout', tone: 'info', text: '这个 App 版本不支持选图，改用内置横线纸。' })
        }

        const missing = fonts.filter((f) => !f.ready)
        if (missing.length) {
          children.push({
            type: 'callout',
            tone: 'info',
            text: `还缺 ${missing.map((f) => f.label).join('、')} 的字体文件：下载后点「导入字体文件」即可。`,
          })
        }
        return { v: 2, type: 'stack', title: '手写稿生成', children }
      },

      data: (scope, emit) => {
        const d = drafts(scope.sessionId)
        const fonts = installedFonts()
        const cur = fonts.find((f) => f.id === d.fontId) || fonts[0]
        emit({
          cls: d.cls,
          name: d.name,
          sid: d.sid,
          text: d.text.length > 400 ? '' : d.text,
          fontId: d.fontId,
          format: d.format,
          capture: d.capture || 'scan',
          paperPath: d.paperPath,
          curLabel: cur ? (cur.ready ? cur.label : '缺字体文件') : '—',
        })
        return () => {}
      },

      actions: {
        fontSel: (scope, event) => {
          const id = event?.value?.value
          if (!id) return { toast: '没选中' }
          const font = installedFonts().find((f) => f.id === id)
          if (!font?.ready) return { toast: `${font ? font.label : id}还没装字体文件` }
          state.set(scope.sessionId, { ...drafts(scope.sessionId), fontId: id })
          return { toast: `字体：${font.label}`, refresh: true }
        },

        weightSel: (scope, event) => {
          const v = event?.value?.value
          if (!v) return { toast: '没选中' }
          state.set(scope.sessionId, { ...drafts(scope.sessionId), weight: v })
          const name = { thin: '细', normal: '标准', thick: '粗' }[v] || v
          return { toast: `笔画：${name}`, refresh: true }
        },

        fmtSel: (scope, event) => {
          const v = event?.value?.value
          if (!v) return { toast: '没选中' }
          state.set(scope.sessionId, { ...drafts(scope.sessionId), format: v })
          const name = v === 'png' ? '照片' : v === 'pdf' ? 'PDF' : '照片+PDF'
          return { toast: `格式：${name}`, refresh: true }
        },

        capSel: (scope, event) => {
          const v = event?.value?.value
          if (!v) return { toast: '没选中' }
          state.set(scope.sessionId, { ...drafts(scope.sessionId), capture: v })
          return { toast: v === 'photo' ? '风格：宿舍实拍' : '风格：扫描平铺', refresh: true }
        },

        clearPaper: (scope) => {
          state.set(scope.sessionId, { ...drafts(scope.sessionId), paperPath: '' })
          return { toast: '改用内置横线纸', refresh: true }
        },

        paper: () => ({ type: 'pickFile', action: 'paperPicked', maxFiles: 1 }),

        font: () => ({ type: 'pickFile', action: 'fontPicked', maxFiles: 1 }),

        fontPicked: async (scope, event) => {
          const v = event?.value
          if (!v || v.status !== 'selected' || !v.files?.length) {
            return { toast: v?.status === 'cancelled' ? '已取消' : '没拿到文件' }
          }
          const f = v.files[0]
          const raw = String(f.name || 'font.ttf')
          const base = path.basename(raw).replace(/[\\/:*?"<>|]/g, '_')
          if (!/\.(ttf|otf|ttc)$/i.test(base)) return { toast: '要选 ttf / otf / ttc 字体文件' }
          try {
            const buf = await ctx.dshGo.readPickedFile(f.handle)
            fs.mkdirSync(FONT_DIR, { recursive: true })
            const dest = path.join(FONT_DIR, base)
            fs.writeFileSync(dest, Buffer.from(buf))
            const hit = installedFonts().find((x) => x.file === dest)
            if (hit) {
              spawn(PY, [path.join(HERE, 'lib/preview.py'), dest, previewOf(hit.id), hit.label], { stdio: 'ignore' })
              state.set(scope.sessionId, { ...drafts(scope.sessionId), fontId: hit.id })
            }
            return { toast: `已导入 ${base.replace(/\.[^.]+$/, '')}，重开面板可选` }
          } catch {
            return { toast: '字体导入失败' }
          }
        },

        paperPicked: async (scope, event) => {
          const v = event?.value
          if (!v || v.status !== 'selected' || !v.files?.length) {
            return { toast: v?.status === 'cancelled' ? '已取消' : '没拿到照片' }
          }
          try {
            const buf = await ctx.dshGo.readPickedFile(v.files[0].handle)
            const dir = path.join(HERE, 'paper')
            fs.mkdirSync(dir, { recursive: true })
            const file = path.join(dir, `paper-${Date.now()}.jpg`)
            fs.writeFileSync(file, Buffer.from(buf))
            prune(dir, 8)
            state.set(scope.sessionId, { ...drafts(scope.sessionId), paperPath: file })
            return { toast: '纸张照片已保存，生成时生效' }
          } catch {
            return { toast: '照片读取失败' }
          }
        },

        generate: (scope) => {
          const d = { ...drafts(scope.sessionId) }
          if (!d.text.trim()) return { toast: '还没有正文：先粘到输入框点「带入手写」' }
          if (Buffer.byteLength(d.text, 'utf8') > 20000) return { toast: '正文太长，分两次生成' }
          const font = installedFonts().find((f) => f.id === d.fontId)
          if (!font?.ready) return { toast: `${font ? font.label : '这个字体'}还没装字体文件` }
          if (job(scope.sessionId).running) return { toast: '正在生成，稍等一下' }

          const dir = path.join(HERE, 'work')
          fs.mkdirSync(dir, { recursive: true })
          const txt = path.join(dir, `in-${Date.now()}.txt`)
          fs.writeFileSync(txt, d.text, 'utf8')
          prune(dir, 20)

          const stamp = new Date().toISOString().slice(5, 19).replace(/[-:T]/g, '')
          const base = `${d.name || '手写稿'}-${stamp}`
          const status = path.join(dir, `status-${Date.now()}.json`)
          const args = [
            '--text', txt, '--font', font.file, '--out', OUT_ROOT,
            '--name', base, '--preset', d.capture === 'photo' ? 'normal_homework' : 'careful_student', '--format', d.format,
            '--status', status, '--weight', d.weight || 'thin',
          ]
          if (d.paperPath) args.push('--paper', d.paperPath)
          const head = [d.cls, d.name, d.sid].filter(Boolean).join('   ')
          if (head) args.push('--header', head)

          const child = spawn(PY, [PIPELINE, ...args], { detached: true, stdio: 'ignore' })
          child.unref()
          jobs.set(scope.sessionId, { status, at: Date.now(), base })
          state.set(scope.sessionId, { ...d })
          return { toast: '已开始生成，1~2 分钟后点「查看结果」' }
        },

        check: (scope) => {
          // 优先看本次任务；引擎重启过 job 表会空，就退回目录里最新的状态文件
          let statusPath = job(scope.sessionId).status
          if (!statusPath) {
            const dir = path.join(HERE, 'work')
            try {
              const latest = fs.readdirSync(dir)
                .filter((f) => f.startsWith('status-'))
                .map((f) => ({ f: path.join(dir, f), t: fs.statSync(path.join(dir, f)).mtimeMs }))
                .sort((a, b) => b.t - a.t)[0]
              statusPath = latest?.f
            } catch {}
          }
          if (!statusPath || !fs.existsSync(statusPath)) return { toast: '还没有生成记录' }

          let info = null
          try {
            info = JSON.parse(fs.readFileSync(statusPath, 'utf8'))
          } catch {
            return { toast: '还在生成，稍等再点' }
          }
          if (info.state === 'error') return { toast: info.error || '生成失败' }

          const file = info.pdf || info.images?.[0] || ''
          const chk = info.check
          state.set(scope.sessionId, { ...drafts(scope.sessionId), out: file, check: chk })
          const name = file ? path.basename(file) : ''
          const stateText = chk ? (chk.ok ? ' · 自检通过' : ` · 自检${chk.issues?.length || 0}条问题`) : ''
          return { toast: `${chk && !chk.ok ? '有警告 ' : '完成 '}${info.pages} 页 · ${name}${stateText}`.slice(0, 40), refresh: true }
        },

        reset: (scope) => {
          state.set(scope.sessionId, { ...drafts(scope.sessionId), cls: '', name: '', sid: '', text: '', buffer: '' })
          return { toast: '已清空', refresh: true }
        },

      },
    })
  })
}
