// qual-pipeline · Hermes Desktop 插件页
// 资质批量整理：合并 → 统一 A4 → 逐页盖章 → 归档（产物目录与资质整理平台一致）
// 规则：不写 JSX 语法（用 jsx()），只 import @hermes/plugin-sdk 与 react，颜色一律走主题变量。
import { host, PALETTE_AREA, ROUTES_AREA, SIDEBAR_NAV_AREA } from '@hermes/plugin-sdk'
import { useCallback, useEffect, useRef, useState } from 'react'
import { jsx } from 'react/jsx-runtime'

const ID = 'qual-pipeline'
const ROUTE = '/qual-pipeline'
const API = '/api/plugins/qual-pipeline'
const SKEY = 'qual.pipeline.settings.v1'

const PHASE_TEXT = {
  start: '准备',
  discover: '找产品',
  merge: '合并',
  stamp: '盖章',
  archive: '归档',
  done: '完成',
}

const STAGES = [
  { id: 'merge,stamp,archive', label: '全跑：合并 → 盖章 → 归档' },
  { id: 'merge', label: '只合并（先看合并得对不对）' },
  { id: 'merge,stamp', label: '合并 + 盖章（先不归档）' },
  { id: 'stamp,archive', label: '只盖章 + 归档（用上一步的合并件）' },
]

const WIDTH_PRESETS = [38, 40, 44, 55]

const CSS = `
.qp-page { height: 100%; overflow-y: auto; padding: 24px 30px 40px; font-size: 14px; line-height: 1.6; box-sizing: border-box; }
.qp-head { display: flex; align-items: baseline; gap: 14px; margin-bottom: 20px; flex-wrap: wrap; }
.qp-h1 { font-size: 18px; font-weight: 650; margin: 0; color: var(--ui-text, #111); }
.qp-sub { font-size: 13px; color: var(--ui-text-secondary, #555); }
.qp-card { border: 1px solid var(--ui-stroke-tertiary, rgba(128,128,128,0.18)); border-radius: 10px;
  padding: 20px 22px 22px; margin-bottom: 18px; display: flex; flex-direction: column; gap: 14px; }
.qp-card-head { display: flex; align-items: center; gap: 10px; }
.qp-step { width: 20px; height: 20px; flex: none; border-radius: 50%; font-size: 12.5px; font-weight: 700;
  display: inline-flex; align-items: center; justify-content: center;
  background: color-mix(in srgb, var(--ui-accent, #5b6cf9) 16%, transparent); color: var(--ui-accent, #5b6cf9); }
.qp-step-on { background: rgba(26,127,55,0.14); color: #1a7f37; }
.qp-card-title { font-size: 14.5px; font-weight: 650; color: var(--ui-text, #111); }
.qp-row { display: flex; align-items: center; gap: 12px; row-gap: 10px; flex-wrap: wrap; }
.qp-row-grow { flex: 1; min-width: 0; }
.qp-label { font-size: 13px; font-weight: 500; color: var(--ui-text-secondary, #555); }
.qp-input { flex: 1; min-width: 240px; box-sizing: border-box; padding: 9px 12px; border-radius: 6px; font-size: 13.5px;
  background: transparent; color: var(--ui-text, #111); font-family: inherit;
  border: 1px solid var(--ui-stroke-secondary, rgba(128,128,128,0.45)); }
.qp-input:focus { outline: none; border-color: var(--ui-accent, #5b6cf9); }
.qp-num { width: 88px; box-sizing: border-box; padding: 8px 10px; border-radius: 6px; font-size: 13.5px;
  background: transparent; color: var(--ui-text, #111); font-family: inherit; text-align: center;
  border: 1px solid var(--ui-stroke-secondary, rgba(128,128,128,0.45)); }
.qp-num:focus { outline: none; border-color: var(--ui-accent, #5b6cf9); }
.qp-select { box-sizing: border-box; padding: 7px 9px; border-radius: 6px; font-size: 13.5px;
  background: transparent; color: var(--ui-text, #111); font-family: inherit;
  border: 1px solid var(--ui-stroke-secondary, rgba(128,128,128,0.45)); }
.qp-btn { padding: 7px 13px; border-radius: 6px; font-size: 13px; font-weight: 500; cursor: pointer; white-space: nowrap;
  background: transparent; color: var(--ui-text, #111);
  border: 1px solid var(--ui-stroke-secondary, rgba(128,128,128,0.45)); }
.qp-btn:hover:not(:disabled) { background: rgba(128,128,128,0.14); }
.qp-btn:disabled { opacity: .5; cursor: default; }
.qp-btn-primary { background: var(--ui-accent, #5b6cf9); color: #fff; border-color: transparent; font-weight: 600; padding: 9px 22px; font-size: 13.5px; }
.qp-btn-primary:hover:not(:disabled) { filter: brightness(1.08); background: var(--ui-accent, #5b6cf9); }
.qp-btn-sm { padding: 4px 10px; font-size: 12.5px; }
.qp-chip { padding: 4px 10px; border-radius: 999px; font-size: 12.5px; cursor: pointer; font-weight: 600;
  background: transparent; color: var(--ui-text-secondary, #555);
  border: 1px solid var(--ui-stroke-tertiary, rgba(128,128,128,0.28)); }
.qp-chip:hover { background: rgba(128,128,128,0.12); }
.qp-chip-on { background: color-mix(in srgb, var(--ui-accent, #5b6cf9) 15%, transparent);
  color: var(--ui-accent, #5b6cf9); border-color: transparent; }
.qp-hint { font-size: 13px; color: var(--ui-text-secondary, #555); }
.qp-mono { font-family: ui-monospace, Consolas, monospace; font-size: 12.5px; word-break: break-all; }
.qp-warn { color: #8a5b00; }
.qp-err { color: #cf222e; font-size: 13px; }
.qp-ok { color: #1a7f37; }
.qp-bar { height: 4px; border-radius: 3px; background: rgba(128,128,128,0.2); overflow: hidden; }
.qp-bar-in { height: 100%; background: var(--ui-accent, #5b6cf9); transition: width .25s ease; }
.qp-kv { display: flex; gap: 10px; font-size: 13.5px; align-items: baseline; }
.qp-kv > span:first-child { color: var(--ui-text-secondary, #555); min-width: 52px; }
.qp-list { margin: 2px 0 0; padding: 0; list-style: none; display: flex; flex-direction: column; gap: 6px; }
.qp-item { display: flex; align-items: center; gap: 10px; padding: 8px 11px; border-radius: 6px;
  border: 1px solid var(--ui-stroke-tertiary, rgba(128,128,128,0.14)); }
.qp-item:hover { background: rgba(128,128,128,0.06); }
.qp-item-main { flex: 1; min-width: 0; }
.qp-item-sub { font-size: 12.5px; color: var(--ui-text-secondary, #555); }
.qp-details { border: 1px solid var(--ui-stroke-tertiary, rgba(128,128,128,0.18)); border-radius: 6px; padding: 8px 11px; }
.qp-details summary { cursor: pointer; font-size: 13px; font-weight: 500; }
.qp-details ul { margin: 8px 0 0; padding-left: 18px; font-size: 12.5px; color: var(--ui-text-secondary, #555); }
.qp-mask { position: fixed; inset: 0; background: rgba(0,0,0,0.38); display: flex; align-items: center;
  justify-content: center; z-index: 9999; }
.qp-dialog { background: var(--ui-bg, #fff); border: 1px solid var(--ui-stroke-secondary, rgba(128,128,128,0.35));
  border-radius: 10px; padding: 16px 18px; width: 620px; max-height: 82vh; overflow-y: auto;
  box-shadow: 0 18px 50px rgba(0,0,0,0.28); display: flex; flex-direction: column; gap: 11px; }
.qp-dialog-head { display: flex; align-items: center; gap: 10px; }
.qp-seal-thumb { width: 74px; height: 74px; object-fit: contain; border-radius: 6px;
  border: 1px solid var(--ui-stroke-tertiary, rgba(128,128,128,0.2)); background: rgba(128,128,128,0.06); }
.qp-seal-thumb-sm { width: 40px; height: 40px; object-fit: contain; }
.qp-badge { display: inline-block; padding: 1px 9px; border-radius: 999px; font-size: 12.5px; font-weight: 600; }
.qp-badge-ok { background: rgba(26,127,55,0.13); color: #1a7f37; }
.qp-badge-warn { background: rgba(154,103,0,0.15); color: #8a5b00; }
.qp-field { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
.qp-field-label { font-size: 13px; font-weight: 500; color: var(--ui-text-secondary, #555); min-width: 96px; }
.qp-picker { position: relative; display: inline-block; }
.qp-picker-btn { display: inline-flex; align-items: center; justify-content: space-between; gap: 14px;
  padding: 8px 12px; border-radius: 6px; font-size: 13.5px; cursor: pointer; font-family: inherit;
  background: transparent; color: var(--ui-text, #111); text-align: left;
  border: 1px solid var(--ui-stroke-secondary, rgba(128,128,128,0.45)); }
.qp-picker-btn:hover { background: rgba(128,128,128,0.1); }
.qp-picker-btn:disabled { opacity: .5; cursor: default; }
.qp-picker-caret { font-size: 10px; color: var(--ui-text-secondary, #555); line-height: 1; }
.qp-picker-panel { position: absolute; top: calc(100% + 6px); left: 0; min-width: 100%; box-sizing: border-box;
  max-height: 300px; overflow-y: auto; padding: 6px; z-index: 4000;
  display: flex; flex-direction: column; gap: 2px;
  background: var(--ui-bg, #fff); border: 1px solid var(--ui-stroke-secondary, rgba(128,128,128,0.4));
  border-radius: 8px; box-shadow: 0 14px 36px rgba(0,0,0,0.22); }
.qp-picker-item { padding: 9px 12px; border-radius: 6px; font-size: 13.5px; cursor: pointer;
  color: var(--ui-text, #111); white-space: nowrap; }
.qp-picker-item:hover { background: rgba(128,128,128,0.14); }
.qp-picker-item-on { background: color-mix(in srgb, var(--ui-accent, #5b6cf9) 14%, transparent);
  color: var(--ui-accent, #5b6cf9); font-weight: 600; }
.qp-fb-mask { position: fixed; inset: 0; background: rgba(0,0,0,0.42); display: flex; align-items: center; justify-content: center; z-index: 9998; }
.qp-fb { width: min(920px, 94vw); height: min(78vh, 720px); display: flex; flex-direction: column;
  background: var(--ui-bg, #fff); border: 1px solid var(--ui-stroke-secondary, rgba(128,128,128,0.35));
  border-radius: 12px; box-shadow: 0 24px 60px rgba(0,0,0,0.3); overflow: hidden; }
.qp-fb-head { display: flex; align-items: center; gap: 12px; padding: 16px 20px;
  border-bottom: 1px solid var(--ui-stroke-tertiary, rgba(128,128,128,0.16)); flex: none; }
.qp-fb-title { font-size: 15px; font-weight: 650; color: var(--ui-text, #111); }
.qp-fb-body { flex: 1; min-height: 0; display: flex; }
.qp-fb-side { width: 218px; flex: none; overflow-y: auto; padding: 12px 10px;
  border-right: 1px solid var(--ui-stroke-tertiary, rgba(128,128,128,0.16)); display: flex; flex-direction: column; gap: 3px; }
.qp-fb-side-title { font-size: 12px; font-weight: 600; color: var(--ui-text-quaternary, #888); padding: 8px 10px 4px; }
.qp-fb-side-item { padding: 8px 11px; border-radius: 6px; font-size: 13.5px; cursor: pointer;
  color: var(--ui-text-secondary, #555); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.qp-fb-side-item:hover { background: rgba(128,128,128,0.12); color: var(--ui-text, #111); }
.qp-fb-side-on { background: color-mix(in srgb, var(--ui-accent, #5b6cf9) 13%, transparent);
  color: var(--ui-accent, #5b6cf9); font-weight: 600; }
.qp-fb-main { flex: 1; min-width: 0; display: flex; flex-direction: column; }
.qp-fb-bar { display: flex; align-items: center; gap: 10px; padding: 12px 18px; flex: none;
  border-bottom: 1px solid var(--ui-stroke-tertiary, rgba(128,128,128,0.12)); }
.qp-fb-path { flex: 1; min-width: 0; font-size: 12.5px; color: var(--ui-text-secondary, #555);
  font-family: ui-monospace, Consolas, monospace; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.qp-fb-list { flex: 1; overflow-y: auto; padding: 8px 12px 16px; display: flex; flex-direction: column; gap: 1px; }
.qp-fb-dir { display: flex; align-items: center; gap: 10px; padding: 9px 12px; border-radius: 6px;
  font-size: 13.5px; cursor: pointer; color: var(--ui-text, #111); }
.qp-fb-dir:hover { background: rgba(128,128,128,0.11); }
.qp-fb-dir-ico { width: 16px; text-align: center; color: var(--ui-text-quaternary, #999); flex: none; }
.qp-fb-empty { padding: 30px 10px; text-align: center; font-size: 13px; color: var(--ui-text-secondary, #555); }
.qp-fb-foot { display: flex; align-items: center; gap: 12px; padding: 14px 20px; flex: none;
  border-top: 1px solid var(--ui-stroke-tertiary, rgba(128,128,128,0.16)); background: rgba(128,128,128,0.04); }
.qp-fb-info { font-size: 12.5px; color: var(--ui-text-secondary, #555); }
.qp-hidden { display: none; }
.qp-thumbs { display: flex; gap: 8px; overflow-x: auto; padding-bottom: 4px; }
.qp-thumb { flex: none; width: 88px; display: flex; flex-direction: column; align-items: center; gap: 3px; }
.qp-thumb img { width: 88px; height: auto; border-radius: 4px; border: 2px solid rgba(128,128,128,0.25); display: block; }
.qp-thumb-on img { border-color: var(--ui-accent, #5b6cf9); }
.qp-thumb-cap { font-size: 11.5px; color: var(--ui-text-secondary, #555); line-height: 1.25; text-align: center; }
.qp-seg { display: flex; align-items: center; gap: 10px; padding: 8px 11px; border-radius: 6px; cursor: pointer;
  border: 1px solid var(--ui-stroke-tertiary, rgba(128,128,128,0.16)); }
.qp-seg:hover { background: rgba(128,128,128,0.06); }
.qp-seg-on { border-color: var(--ui-accent, #5b6cf9); background: color-mix(in srgb, var(--ui-accent, #5b6cf9) 10%, transparent); }
.qp-seg-name { font-size: 13.5px; font-weight: 600; min-width: 120px; }
.qp-seg-pages { font-size: 13px; color: var(--ui-text-secondary, #555); flex: 1; }
.qp-link { font-size: 12.5px; color: var(--ui-accent, #5b6cf9); cursor: pointer; background: none; border: none; padding: 2px 4px; }
`

async function call(ctx, path, opts) {
  const data = await ctx.rest(path, opts)
  if (data && typeof data === 'object') return data
  throw new Error('后端返回了意外的内容')
}

function errorText(err) {
  const raw = String((err && err.message) || err || '')
  if (/404/.test(raw)) return raw + '（后端路由没挂上：确认插件已在「设置 → 插件」启用，必要时重启 Hermes）'
  return raw
}

// 原生 <select> 在桌面壳里弹不出列表（用户实测点不动），这里自己画一个下拉：
// 按钮 + 绝对定位面板，点面板外面自动收起。
function Picker({ value, options, onChange, placeholder, minWidth, disabled }) {
  const [open, setOpen] = useState(false)
  const boxRef = useRef(null)

  useEffect(() => {
    if (!open) return undefined
    const onDoc = (event) => {
      if (boxRef.current && !boxRef.current.contains(event.target)) setOpen(false)
    }
    document.addEventListener('mousedown', onDoc)
    return () => document.removeEventListener('mousedown', onDoc)
  }, [open])

  const items = options || []
  const current = items.find((item) => item.value === value)
  const label = current ? current.label : (placeholder || '请选择')
  const width = minWidth || 220

  return jsx('div', { className: 'qp-picker', ref: boxRef, children: [
    jsx('button', {
      key: 'b', type: 'button', className: 'qp-picker-btn', disabled: !!disabled,
      style: { minWidth: width },
      onClick: () => setOpen(!open),
      children: [
        jsx('span', { key: 'l', children: label }),
        jsx('span', { key: 'c', className: 'qp-picker-caret', children: open ? '▲' : '▼' }),
      ],
    }),
    open
      ? jsx('div', {
        key: 'p', className: 'qp-picker-panel', style: { minWidth: width }, children:
          items.length
            ? items.map((item) => jsx('div', {
              key: item.value,
              className: 'qp-picker-item' + (item.value === value ? ' qp-picker-item-on' : ''),
              onClick: () => { onChange(item.value); setOpen(false) },
              children: item.label,
            }))
            : jsx('div', { className: 'qp-picker-item', children: placeholder || '没有可选项' }),
      })
      : null,
  ] })
}

// 页内文件夹选择器：不用系统那个小对话框（要拖才看得全），这里一次把常用位置、
// 盘符、子目录全摊开，列表自己滚动，窗口大小固定不用挪。
function FolderBrowser({ ctx, initial, onClose, onPick }) {
  const [data, setData] = useState(null)
  const [pathValue, setPathValue] = useState(initial || '')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')

  const go = useCallback(async (target) => {
    setLoading(true)
    setError('')
    try {
      const r = await call(ctx, '/browse?path=' + encodeURIComponent(target || ''))
      if (r && r.ok === false) {
        setError(r.error || '打不开这个文件夹')
      } else {
        setData(r)
        setPathValue(r.path || '')
      }
    } catch (err) {
      setError(errorText(err))
    } finally {
      setLoading(false)
    }
  }, [ctx])

  useEffect(() => { go(initial || '') }, [go, initial])

  const dirs = (data && data.dirs) || []
  const places = (data && data.places) || []
  const drives = (data && data.drives) || []
  const current = (data && data.path) || ''
  const parent = (data && data.parent) || ''

  const pick = () => {
    if (!current) return
    onPick(current)
  }

  return jsx('div', {
    className: 'qp-fb-mask',
    onClick: (event) => { if (event.target === event.currentTarget) onClose() },
    children: jsx('div', { className: 'qp-fb', children: [
      jsx('div', { key: 'head', className: 'qp-fb-head', children: [
        jsx('span', { key: 't', className: 'qp-fb-title', children: '选择待合并资料的文件夹' }),
        jsx('span', { key: 'h', className: 'qp-hint', children: '里面每个子文件夹算一个产品' }),
        jsx('div', { key: 'g', style: { flex: 1 } }),
        jsx('button', { key: 'x', className: 'qp-btn qp-btn-sm', onClick: onClose, children: '关闭' }),
      ] }),

      jsx('div', { key: 'body', className: 'qp-fb-body', children: [
        jsx('div', { key: 'side', className: 'qp-fb-side', children: [
          jsx('div', { key: 'st1', className: 'qp-fb-side-title', children: '常用位置' }),
          ...places.map((item) => jsx('div', {
            key: 'p' + item.path,
            className: 'qp-fb-side-item' + (item.path === current ? ' qp-fb-side-on' : ''),
            title: item.path,
            onClick: () => go(item.path),
            children: item.name,
          })),
          jsx('div', { key: 'st2', className: 'qp-fb-side-title', children: '磁盘' }),
          ...drives.map((drive) => jsx('div', {
            key: 'd' + drive,
            className: 'qp-fb-side-item' + (drive === current ? ' qp-fb-side-on' : ''),
            onClick: () => go(drive),
            children: drive,
          })),
        ] }),

        jsx('div', { key: 'main', className: 'qp-fb-main', children: [
          jsx('div', { key: 'bar', className: 'qp-fb-bar', children: [
            jsx('button', {
              key: 'up', className: 'qp-btn qp-btn-sm', disabled: !parent,
              onClick: () => go(parent), children: '↑ 上一级',
            }),
            jsx('span', { key: 'p', className: 'qp-fb-path', title: current, children: current || '（未选目录）' }),
            loading ? jsx('span', { key: 'l', className: 'qp-hint', children: '读取中…' }) : null,
          ] }),

          jsx('div', { key: 'list', className: 'qp-fb-list', children:
            error
              ? jsx('div', { key: 'e', className: 'qp-fb-empty qp-err', children: error })
              : (dirs.length
                ? dirs.map((item) => jsx('div', {
                  key: item.path,
                  className: 'qp-fb-dir',
                  title: item.path,
                  onClick: () => go(item.path),
                  children: [
                    jsx('span', { key: 'i', className: 'qp-fb-dir-ico', children: '▸' }),
                    jsx('span', { key: 'n', children: item.name }),
                  ],
                }))
                : jsx('div', { key: 'e', className: 'qp-fb-empty', children: current ? '这个文件夹里没有子文件夹，可以直接选它。' : '从左边挑一个位置，或者在上面贴路径。' })) }),
        ] }),
      ] }),

      jsx('div', { key: 'foot', className: 'qp-fb-foot', children: [
        jsx('input', {
          key: 'i', className: 'qp-input', value: pathValue, spellCheck: false,
          placeholder: '也可以直接把路径粘在这里，回车跳转',
          onChange: (event) => setPathValue(event.target.value),
          onKeyDown: (event) => { if (event.key === 'Enter') go(pathValue) },
        }),
        jsx('button', { key: 'j', className: 'qp-btn', disabled: !pathValue, onClick: () => go(pathValue), children: '跳转' }),
        jsx('div', { key: 'g', style: { flex: 1 } }),
        jsx('span', { key: 'info', className: 'qp-fb-info', children: data
          ? ('这个文件夹认到 ' + (data.products || 0) + ' 个产品、' + (data.files || 0) + ' 份 PDF')
          : '' }),
        jsx('button', { key: 'c', className: 'qp-btn', onClick: onClose, children: '取消' }),
        jsx('button', {
          key: 'o', className: 'qp-btn qp-btn-primary', disabled: !current,
          onClick: pick, children: '用这个文件夹',
        }),
      ] }),
    ] }),
  })
}

// 把 [4,5,6,7] 折成 "4-7"
function pagesToSpec(pages) {
  const list = (pages || []).slice().sort((a, b) => a - b)
  if (!list.length) return ''
  const parts = []
  let start = list[0]
  let prev = list[0]
  for (let i = 1; i < list.length; i += 1) {
    if (list[i] === prev + 1) { prev = list[i]; continue }
    parts.push(start === prev ? String(start) : start + '-' + prev)
    start = list[i]
    prev = list[i]
  }
  parts.push(start === prev ? String(start) : start + '-' + prev)
  return parts.join(',')
}

// "4-7" 或 "4,6" → [4,5,6,7]，越界就抛错（文字）
function parsePageSpec(spec, total) {
  const wanted = new Set()
  String(spec || '').replace(/，/g, ',').replace(/、/g, ',').replace(/－/g, '-').split(',').forEach((chunk) => {
    const text = chunk.trim()
    if (!text) return
    if (text.indexOf('-') >= 0) {
      const pair = text.split('-')
      let a = parseInt(pair[0], 10)
      let b = parseInt(pair[1], 10)
      if (!Number.isFinite(a) || !Number.isFinite(b)) throw new Error('页码看不懂：' + text)
      if (a > b) { const t = a; a = b; b = t }
      for (let n = a; n <= b; n += 1) wanted.add(n)
    } else {
      const n = parseInt(text, 10)
      if (!Number.isFinite(n)) throw new Error('页码看不懂：' + text)
      wanted.add(n)
    }
  })
  const list = Array.from(wanted).sort((a, b) => a - b)
  if (!list.length) throw new Error('要填页码，比如 4-7')
  const bad = list.filter((n) => n < 1 || n > total)
  if (bad.length) throw new Error('这份 PDF 只有 ' + total + ' 页，' + bad.join(',') + ' 超出范围')
  return list
}

function groupKinds(kinds) {
  const groups = []
  ;(kinds || []).forEach((kind, index) => {
    if (!kind || kind === '其他') return
    let found = groups.find((item) => item.name === kind)
    if (!found) { found = { name: kind, pages: [] }; groups.push(found) }
    found.pages.push(index + 1)
  })
  return groups
}

function ReplaceCard({ ctx, workspace, onChanged }) {
  const [path, setPath] = useState('')
  const [inspecting, setInspecting] = useState(false)
  const [insp, setInsp] = useState(null)
  const [kinds, setKinds] = useState([])
  const [targetName, setTargetName] = useState('')
  const [editing, setEditing] = useState('')
  const [editText, setEditText] = useState('')
  const [manualName, setManualName] = useState('营业执照')
  const [manualSpec, setManualSpec] = useState('')
  const [newFile, setNewFile] = useState('')
  const [picking, setPicking] = useState(false)
  const [plan, setPlan] = useState(null)
  const [planning, setPlanning] = useState(false)
  const [applying, setApplying] = useState(false)
  const [result, setResult] = useState(null)
  const [error, setError] = useState('')

  const groups = groupKinds(kinds)
  const target = groups.find((item) => item.name === targetName) || null
  const targetSpec = target ? pagesToSpec(target.pages) : ''

  const reset = () => {
    setInsp(null); setKinds([]); setTargetName(''); setEditing(''); setEditText('')
    setNewFile(''); setPlan(null); setResult(null); setError('')
  }

  const [clipBusy, setClipBusy] = useState(false)
  const readClipboard = async () => {
    setError('')
    setClipBusy(true)
    try {
      const data = await call(ctx, '/clipboard-file', { method: 'POST', body: {}, timeoutMs: 30000 })
      if (data && data.ok && data.path) {
        setPath(String(data.path).replace(/^["']|["']$/g, ''))
        setInsp(null); setNewFile(''); setPlan(null); setResult(null)
      } else {
        setError((data && data.error) || '剪贴板里没有文件或路径')
      }
    } catch (err) {
      setError(errorText(err))
    } finally {
      setClipBusy(false)
    }
  }

  const onPasteIn = (event) => {
    const text = (event.clipboardData && event.clipboardData.getData('text/plain')) || ''
    const files = (event.clipboardData && event.clipboardData.files) || []
    if (text.trim()) return // 普通文字：让浏览器自己粘
    if (!files.length) return
    event.preventDefault()
    const first = files[0]
    if (first && first.path) { // Electron 的文件对象带真实路径
      setPath(first.path)
      setInsp(null); setNewFile(''); setPlan(null); setResult(null)
      return
    }
    readClipboard()
  }

  const onDropIn = (event) => {
    const files = (event.dataTransfer && event.dataTransfer.files) || []
    if (!files.length) return
    event.preventDefault()
    if (files[0].path) {
      setPath(files[0].path)
      setInsp(null); setNewFile(''); setPlan(null); setResult(null)
    } else {
      readClipboard()
    }
  }

  const manualAdd = () => {
    if (!insp) return
    try {
      const pages = parsePageSpec(manualSpec, insp.pages)
      const next = kinds.map((kind) => (kind === manualName ? '其他' : kind))
      pages.forEach((n) => { next[n - 1] = manualName })
      setKinds(next)
      setTargetName(manualName)
      setPlan(null)
      setError('')
      setManualSpec('')
    } catch (err) {
      setError(err && err.message ? err.message : String(err))
    }
  }

  const doInspect = async () => {
    setError(''); setResult(null); setPlan(null)
    const raw = (path || '').trim()
    if (!raw) { setError('先把 PDF 路径粘进来'); return }
    setInspecting(true)
    try {
      const data = await call(ctx, '/replace/inspect', {
        method: 'POST', body: { path: raw }, timeoutMs: 240000,
      })
      if (!data || data.ok === false) { setError((data && data.error) || '识别失败'); setInsp(null); return }
      setInsp(data)
      const nextKinds = (data.kinds && data.kinds.length) ? data.kinds.slice() : new Array(data.pages).fill('其他')
      setKinds(nextKinds)
      const found = groupKinds(nextKinds)
      setTargetName(found.length ? found[0].name : '')
      setNewFile(''); setPlan(null); setEditing('')
    } catch (err) {
      setError(errorText(err))
    } finally {
      setInspecting(false)
    }
  }

  const commitEdit = (name) => {
    if (!insp) return
    try {
      const pages = parsePageSpec(editText, insp.pages)
      const next = kinds.map((kind) => (kind === name ? '其他' : kind))
      pages.forEach((n) => { next[n - 1] = name })
      setKinds(next)
      setEditing('')
      setPlan(null)
      setError('')
    } catch (err) {
      setError(err && err.message ? err.message : String(err))
    }
  }

  const pickNewClipboard = async () => {
    setError('')
    try {
      const data = await call(ctx, '/clipboard-file', { method: 'POST', body: {}, timeoutMs: 20000 })
      if (data && data.ok && data.path) {
        setNewFile(String(data.path).replace(/^["']|["']$/g, ''))
        setPlan(null); setResult(null)
      } else {
        setError('剪贴板里没有文件：先在资源管理器里复制新证件的文件，再点这里')
      }
    } catch (err) {
      setError(errorText(err))
    }
  }

  const pickNew = async () => {
    setError(''); setPicking(true)
    try {
      // 选文件框要等人操作，后端拆成 先开框 → 轮询结果（IPC 有 30 秒硬超时，不能干等）
      const start = await call(ctx, '/pick-file/start', { method: 'POST', body: { initial: (path || '').trim() } })
      if (!start || !start.ok || !start.token) {
        setError((start && start.error) || '打不开选文件框')
        return
      }
      const token = start.token
      const deadline = Date.now() + 180000
      while (Date.now() < deadline) {
        await new Promise((resolve) => setTimeout(resolve, 700))
        const res = await call(ctx, '/pick-file/result?token=' + encodeURIComponent(token), { method: 'GET' })
        if (!res || res.ok === false) { setError((res && res.error) || '读不到选文件结果'); return }
        if (res.done) {
          if (res.path) {
            setNewFile(res.path)
            setPlan(null); setResult(null)
          } else {
            setError(res.error || '没选到文件')
          }
          return
        }
      }
      setError('选文件框等了 3 分钟没动静，重新点一次')
    } catch (err) {
      setError(errorText(err))
    } finally {
      setPicking(false)
    }
  }

  useEffect(() => {
    let alive = true
    if (!newFile || !targetSpec) { setPlan(null); return () => { alive = false } }
    setPlanning(true)
    call(ctx, '/replace/plan', {
      method: 'POST',
      body: { path: (path || '').trim(), pages: targetSpec, newFile, workspace },
      timeoutMs: 120000,
    })
      .then((data) => {
        if (!alive) return
        if (data && data.ok === false) { setPlan(null); setError(data.error || '生成计划失败') }
        else { setPlan(data); setError('') }
      })
      .catch((err) => { if (alive) setError(errorText(err)) })
      .finally(() => { if (alive) setPlanning(false) })
    return () => { alive = false }
  }, [ctx, newFile, targetSpec, path, workspace])

  const doApply = async () => {
    setError(''); setApplying(true); setResult(null)
    try {
      const data = await call(ctx, '/replace/apply', {
        method: 'POST',
        body: { path: (path || '').trim(), pages: targetSpec, newFile, workspace },
        timeoutMs: 600000,
      })
      if (!data || data.ok === false) { setError((data && data.error) || '替换失败'); return }
      setResult(data)
      if (onChanged) onChanged()
    } catch (err) {
      setError(errorText(err))
    } finally {
      setApplying(false)
    }
  }

  return jsx('div', { className: 'qp-card', children: [
    jsx('div', { key: 'h', className: 'qp-card-head', children: [
      jsx('span', { key: 'n', className: 'qp-step', children: '换' }),
      jsx('span', { key: 't', className: 'qp-card-title', children: '替换（换掉某几页，同步所有同名归档件）' }),
    ] }),

    // 1 粘贴路径 → 认页
    jsx('div', { key: 's1', className: 'qp-row', children: [
      jsx('input', {
        key: 'i', className: 'qp-input', value: path, spellCheck: false,
        placeholder: '在资源管理器里复制文件，点这里直接 Ctrl+V（或点右边「粘贴」），也可以拖文件进来',
        onChange: (event) => setPath(event.target.value),
        onPaste: onPasteIn,
        onDrop: onDropIn,
      }),
      jsx('button', {
        key: 'p', className: 'qp-btn', disabled: clipBusy, onClick: readClipboard,
        children: clipBusy ? '读剪贴板…' : '粘贴剪贴板里的文件',
      }),
      jsx('button', {
        key: 'b', className: 'qp-btn', disabled: inspecting, onClick: doInspect,
        children: inspecting ? '识别中…' : '识别这几页是什么',
      }),
      insp ? jsx('button', { key: 'c', className: 'qp-btn', onClick: reset, children: '清空' }) : null,
    ] }),

    insp
      ? jsx('div', { key: 'insp', style: { display: 'flex', flexDirection: 'column', gap: 10 }, children: [
        jsx('div', { key: 'meta', className: 'qp-hint', children: [
          insp.name + ' · 共 ' + insp.pages + ' 页',
          insp.model ? ' · 认出用 ' + insp.model : '',
          insp.visionError ? jsx('span', { key: 've', className: 'qp-warn', children: ' · 模型没认出来（' + insp.visionError + '），下面手动点页分类' }) : null,
        ] }),
        jsx('div', { key: 'thumbs', className: 'qp-thumbs', children: (insp.thumbs || []).map((src, index) => {
          const kind = kinds[index] || '其他'
          const on = !!(target && target.pages.indexOf(index + 1) >= 0)
          return jsx('div', { key: 't' + index, className: 'qp-thumb' + (on ? ' qp-thumb-on' : ''), children: [
            jsx('img', { key: 'i', src, alt: '第' + (index + 1) + '页' }),
            jsx('span', { key: 'c', className: 'qp-thumb-cap', children: (index + 1) + ' · ' + kind }),
          ] })
        }) }),
        groups.length
          ? jsx('div', { key: 'segs', style: { display: 'flex', flexDirection: 'column', gap: 6 }, children: groups.map((group) => {
            const on = group.name === targetName
            const isEditing = editing === group.name
            return jsx('div', {
              key: group.name, className: 'qp-seg' + (on ? ' qp-seg-on' : ''),
              onClick: () => { if (!isEditing) setTargetName(group.name) },
              children: [
                jsx('span', { key: 'n', className: 'qp-seg-name', children: group.name }),
                isEditing
                  ? jsx('input', {
                    key: 'in', className: 'qp-input', value: editText, style: { minWidth: 120, flex: '0 0 160px' },
                    placeholder: '如 4-7', onChange: (event) => setEditText(event.target.value),
                    onClick: (event) => event.stopPropagation(),
                  })
                  : jsx('span', { key: 'p', className: 'qp-seg-pages', children: '第 ' + pagesToSpec(group.pages) + ' 页' }),
                isEditing
                  ? jsx('button', {
                    key: 'ok', className: 'qp-btn qp-btn-sm',
                    onClick: (event) => { event.stopPropagation(); commitEdit(group.name) },
                    children: '保存',
                  })
                  : jsx('button', {
                    key: 'e', className: 'qp-link',
                    onClick: (event) => {
                      event.stopPropagation()
                      setEditing(group.name); setEditText(pagesToSpec(group.pages)); setTargetName(group.name)
                    },
                    children: '改范围',
                  }),
              ],
            })
          }) })
          : jsx('div', { key: 'noseg', className: 'qp-hint qp-warn', children: '没认出任何一类。看上面缩略图的页码，在下面手工指定。' }),
        jsx('div', { key: 'manual', className: 'qp-row', children: [
          jsx('span', { key: 'l', className: 'qp-hint', children: '手工指定：' }),
          jsx('select', {
            key: 'n', className: 'qp-select', value: manualName,
            onChange: (event) => setManualName(event.target.value),
            children: ['营业执照', '食品生产许可证', '检测报告'].map((name) =>
              jsx('option', { key: name, value: name, children: name })),
          }),
          jsx('span', { key: 'p', className: 'qp-hint', children: '第' }),
          jsx('input', {
            key: 'i', className: 'qp-input', value: manualSpec, placeholder: '如 4-7',
            style: { flex: '0 0 130px', minWidth: 90 },
            onChange: (event) => setManualSpec(event.target.value),
          }),
          jsx('span', { key: 'y', className: 'qp-hint', children: '页' }),
          jsx('button', { key: 'b', className: 'qp-btn qp-btn-sm', onClick: manualAdd, children: '设为这一类' }),
        ] }),
      ] })
      : null,

    // 2 新文件
    insp
      ? jsx('div', { key: 's2', className: 'qp-row', children: [
        jsx('span', { key: 'l', className: 'qp-field-label', children: '换成' }),
        jsx('button', { key: 'cb', className: 'qp-btn', onClick: pickNewClipboard, children: '粘贴剪贴板里的新文件' }),
        jsx('button', { key: 'b', className: 'qp-btn', disabled: picking, onClick: pickNew, children: picking ? '等你在框里选…' : '或者选文件…' }),
        newFile
          ? jsx('span', { key: 'f', className: 'qp-mono qp-row-grow', children: newFile })
          : jsx('span', { key: 'h', className: 'qp-hint', children: '新证书/报告：先在资源管理器里复制文件，再点「粘贴剪贴板里的新文件」' }),
      ] })
      : null,

    // 3 确认
    insp && target && newFile
      ? jsx('div', { key: 's3', style: { display: 'flex', flexDirection: 'column', gap: 8 }, children: [
        planning
          ? jsx('div', { key: 'w', className: 'qp-hint', children: '在算会改到哪些文件…' })
          : null,
        plan
          ? jsx('div', { key: 'pl', style: { display: 'flex', flexDirection: 'column', gap: 8 }, children: [
            jsx('div', { key: 'sum', className: 'qp-kv', children: [
              jsx('span', { children: '要换' }),
              jsx('span', { children: '「' + target.name + '」第 ' + targetSpec + ' 页 → 新文件 ' + plan.new_pages + ' 页，这份变成 ' + plan.result_pages + ' 页' }),
            ] }),
            jsx('div', { key: 'tg', className: 'qp-hint', children: '同步修改 ' + (plan.targets || []).length + ' 个同名文件（盖章件按自己的章重新盖）：' }),
            jsx('ul', { key: 'list', className: 'qp-list', children: (plan.targets || []).map((item) => jsx('li', {
              key: item.path, className: 'qp-item', children: [
                jsx('div', { key: 'm', className: 'qp-item-main', children: [
                  jsx('div', { key: 'r', className: 'qp-mono', children: item.relative || item.path }),
                  jsx('div', { key: 's', className: 'qp-item-sub', children: [
                    item.sealed ? ('盖「' + item.seal + '」章') : '未盖章（合并完成）',
                    item.match === false
                      ? jsx('span', { key: 'w', className: 'qp-warn', children: ' · 跳过：' + (item.note || '内容对不上') })
                      : jsx('span', { key: 'o', className: 'qp-ok', children: ' · 会改' }),
                  ] }),
                ] }),
              ],
            })) }),
            jsx('div', { key: 'row', className: 'qp-row', children: [
              jsx('button', {
                key: 'b', className: 'qp-btn qp-btn-primary', disabled: applying, onClick: doApply,
                children: applying ? '正在替换…' : '替换并同步',
              }),
              jsx('span', { key: 'h', className: 'qp-hint', children: '会先把旧文件备份到 工作区\\系统数据\\替换备份\\' }),
            ] }),
          ] })
          : null,
      ] })
      : null,

    error ? jsx('div', { key: 'e', className: 'qp-err', children: error }) : null,

    result
      ? jsx('div', { key: 'res', style: { display: 'flex', flexDirection: 'column', gap: 6 }, children: [
        jsx('div', { key: 'ok', className: 'qp-hint qp-ok', children: '替换完成 · 改到 ' + (result.done || []).length + ' 个文件' + ((result.failed || []).length ? ' · 跳过 ' + result.failed.length + ' 个' : '') }),
        jsx('ul', { key: 'list', className: 'qp-list', children: (result.done || []).map((item) => jsx('li', {
          key: 'd' + item.path, className: 'qp-item', children: [
            jsx('span', { key: 'p', className: 'qp-mono qp-item-main', children: (item.relative || item.path) + '（' + (item.pages || 0) + ' 页，' + (item.action || '') + '）' }),
            jsx('button', { key: 'b', className: 'qp-btn qp-btn-sm', onClick: () => revealPath(ctx, item.path), children: '打开' }),
          ],
        })) }),
        (result.failed || []).length
          ? jsx('details', { key: 'fail', className: 'qp-details', children: [
            jsx('summary', { key: 's', className: 'qp-warn', children: '有 ' + result.failed.length + ' 个没改（点开看）' }),
            jsx('ul', { key: 'u', children: result.failed.map((item, index) => jsx('li', {
              key: 'f' + index, children: (item.relative || item.path) + '：' + (item.error || item.note || ''),
            })) }),
          ] })
          : null,
        result.backup
          ? jsx('div', { key: 'bk', className: 'qp-hint', children: ['旧文件备份在：', jsx('span', { key: 'p', className: 'qp-mono', children: result.backup })] })
          : null,
      ] })
      : null,
  ] })
}

function revealPath(ctx, target) {
  if (!target) return
  call(ctx, '/reveal', { method: 'POST', body: { path: target }, timeoutMs: 30000 }).catch(() => {})
}

function Page({ ctx }) {
  const [state, setState] = useState(null)
  const [loadError, setLoadError] = useState('')
  const [sourceDir, setSourceDir] = useState('')
  const [seal, setSeal] = useState('')
  const [width, setWidth] = useState(40)
  const [stage, setStage] = useState('merge,stamp,archive')
  const [info, setInfo] = useState(null)
  const [job, setJob] = useState(null)
  const [actionError, setActionError] = useState('')
  const [notice, setNotice] = useState('')
  const [sealDlg, setSealDlg] = useState(false)
  const [browser, setBrowser] = useState(false)
  const restored = useRef(false)

  // 记住上次的目录、印章、宽度、阶段
  useEffect(() => {
    try {
      const saved = ctx.storage.get(SKEY, null) || {}
      if (saved.sourceDir) setSourceDir(saved.sourceDir)
      if (saved.seal) setSeal(saved.seal)
      if (Number.isFinite(saved.width)) setWidth(saved.width)
      if (saved.stage) setStage(saved.stage)
    } catch (e) { /* 没记忆也能用 */ }
    restored.current = true
  }, [ctx])

  useEffect(() => {
    if (!restored.current) return
    try {
      ctx.storage.set(SKEY, { sourceDir, seal, width, stage })
    } catch (e) { /* 忽略 */ }
  }, [ctx, sourceDir, seal, width, stage])

  const reload = useCallback(async () => {
    try {
      const payload = await call(ctx, '/state')
      if (payload && payload.ok === false) throw new Error(payload.error || '后端报错')
      setState(payload)
      setLoadError('')
      if (payload.running) setJob(payload.running)
      setSeal((current) => current || (payload.seals && payload.seals[0] && payload.seals[0].name) || '')
    } catch (err) {
      setLoadError(errorText(err))
    }
  }, [ctx])

  useEffect(() => { reload() }, [reload])

  // 跑的时候每秒问一次进度；跑完再刷一次归档列表
  useEffect(() => {
    if (!job || job.status !== 'running') return undefined
    const timer = setInterval(async () => {
      try {
        const payload = await call(ctx, '/progress?job=' + encodeURIComponent(job.id))
        if (payload && payload.job) {
          setJob(payload.job)
          if (payload.job.status !== 'running') reload()
        }
      } catch (e) { /* 下一轮再问 */ }
    }, 1000)
    return () => clearInterval(timer)
  }, [job, ctx, reload])

  // 选了文件夹就看里面认到几个产品
  useEffect(() => {
    let alive = true
    const target = (sourceDir || '').trim()
    if (!target) {
      setInfo(null)
      return () => { alive = false }
    }
    call(ctx, '/browse?path=' + encodeURIComponent(target))
      .then((payload) => { if (alive) setInfo(payload) })
      .catch(() => { if (alive) setInfo(null) })
    return () => { alive = false }
  }, [sourceDir, ctx])

  const running = !!(job && job.status === 'running')
  const total = (job && job.total) || 0
  const done = (job && job.done) || 0
  const percent = running
    ? (total ? Math.min(100, Math.round((done / total) * 100)) : 0)
    : (job && job.status === 'done' ? 100 : 0)
  const seals = (state && state.seals) || []
  const batches = (state && state.batches) || []
  const result = job && job.result

  const openBrowser = () => {
    setActionError('')
    setNotice('')
    setBrowser(true)
  }

  const start = async () => {
    setActionError('')
    setNotice('')
    if (!(sourceDir || '').trim()) {
      setActionError('先选「待合并资料」文件夹')
      return
    }
    if (!seal) {
      setActionError('先在印章库里选一枚印章')
      return
    }
    try {
      const payload = await call(ctx, '/run', {
        method: 'POST',
        body: { sourceDir: sourceDir.trim(), seal, sealWidthMm: Number(width), stage },
        timeoutMs: 30000,
      })
      if (!payload || payload.ok === false) {
        setActionError((payload && payload.error) || '启动失败')
        return
      }
      setJob(payload.job || null)
      setNotice('开始了。产品多的话会跑一会儿，进度每秒刷一次。')
    } catch (err) {
      setActionError(errorText(err))
    }
  }

  const reveal = async (target) => {
    if (!target) return
    try {
      const r = await call(ctx, '/reveal', { method: 'POST', body: { path: target }, timeoutMs: 30000 })
      if (r && r.ok === false) setActionError(r.error || '打不开')
    } catch (err) {
      setActionError(errorText(err))
    }
  }

  const stepClass = (n) => 'qp-step' + (job && job.status === 'done' ? '' : '')
  const sealPreview = useRef(null)
  const [sealUrls, setSealUrls] = useState({})

  useEffect(() => {
    let alive = true
    if (!seals.length) return () => { alive = false }
    ;(async () => {
      const map = {}
      for (const item of seals) {
        try {
          const r = await call(ctx, '/seal-data?name=' + encodeURIComponent(item.name))
          if (r && r.ok && r.dataUrl) map[item.name] = r.dataUrl
        } catch (e) { /* 单张失败不影响列表 */ }
      }
      if (alive) setSealUrls(map)
    })()
    return () => { alive = false }
  }, [ctx, seals.length, state && state.sealDir])

  if (loadError) {
    return jsx('div', { className: 'qp-page', children: [
      jsx('style', { key: 's', children: CSS }),
      jsx('div', { key: 'h', className: 'qp-head', children: [
        jsx('h1', { key: 't', className: 'qp-h1', children: '资质流水线' }),
      ] }),
      jsx('div', { key: 'e', className: 'qp-card', children: [
        jsx('div', { key: 'm', className: 'qp-err', children: '连不上流水线后端：' + loadError }),
        jsx('div', { key: 'h2', className: 'qp-hint', children: '插件后端在网关进程里，第一次装需要在「设置 → 插件」里启用后重启一次 Hermes。' }),
        jsx('div', { key: 'b', className: 'qp-row', children: jsx('button', { className: 'qp-btn', onClick: reload, children: '重试' }) }),
      ] }),
    ] })
  }

  return jsx('div', { className: 'qp-page', children: [
    jsx('style', { key: 's', children: CSS }),
    jsx('div', { key: 'head', className: 'qp-head', children: [
      jsx('h1', { key: 't', className: 'qp-h1', children: '资质流水线' }),
      jsx('span', { key: 's', className: 'qp-sub', children: '合并 → 统一 A4 → 逐页盖章 → 归档（目录和资质整理平台一样）' }),
    ] }),

    // ---------------------------------------------------------------- 1 待合并资料
    jsx('div', { key: 'c1', className: 'qp-card', children: [
      jsx('div', { key: 'h', className: 'qp-card-head', children: [
        jsx('span', { key: 'n', className: stepClass(1), children: '1' }),
        jsx('span', { key: 't', className: 'qp-card-title', children: '待合并资料' }),
      ] }),
      jsx('div', { key: 'r', className: 'qp-row', children: [
        jsx('input', {
          key: 'i', className: 'qp-input', value: sourceDir, spellCheck: false,
          placeholder: '例如 E:\\待合并\\10月批次（里面每个子文件夹算一个产品）',
          onChange: (event) => setSourceDir(event.target.value),
        }),
        jsx('button', { key: 'b', className: 'qp-btn', onClick: openBrowser, children: '选择文件夹…' }),
        sourceDir ? jsx('button', {
          key: 'c', className: 'qp-btn', onClick: () => { setSourceDir(''); setInfo(null) }, children: '清空',
        }) : null,
      ] }),
      sourceDir
        ? (info
          ? jsx('div', { key: 'i', className: 'qp-hint', children: [
            '这个文件夹里认到 ' + (info.products || 0) + ' 个产品、' + (info.files || 0) + ' 份 PDF。',
            info.products ? null : jsx('span', { key: 'w', className: 'qp-warn', children: '　里面没有带 PDF 的子文件夹，合并会没东西可做。' }),
            info.ok === false ? jsx('div', { key: 'e', className: 'qp-err', children: info.error }) : null,
          ] })
          : jsx('div', { key: 'i', className: 'qp-hint', children: '读文件夹中…' }))
        : jsx('div', { key: 'i', className: 'qp-hint', children: '点「浏览…」挑文件夹，或者直接把路径粘进来。' }),
    ] }),

    // ---------------------------------------------------------------- 2 盖章
    jsx('div', { key: 'c2', className: 'qp-card', children: [
      jsx('div', { key: 'h', className: 'qp-card-head', children: [
        jsx('span', { key: 'n', className: stepClass(2), children: '2' }),
        jsx('span', { key: 't', className: 'qp-card-title', children: '电子印章' }),
      ] }),
      jsx('div', { key: 'r', className: 'qp-field', children: [
        jsx('span', { key: 'l', className: 'qp-field-label', children: '印章' }),
        jsx(Picker, {
          key: 's', value: seal, minWidth: 280,
          placeholder: seals.length ? '选一枚印章' : '印章库是空的',
          options: seals.map((item) => ({ value: item.name, label: item.name })),
          onChange: (next) => setSeal(next),
        }),
        jsx('button', { key: 'm', className: 'qp-btn', onClick: () => setSealDlg(true), children: '印章管理' }),
      ] }),
      jsx('div', { key: 'r2', className: 'qp-field', children: [
        jsx('span', { key: 'l', className: 'qp-field-label', children: '可见章体宽度' }),
        jsx('input', {
          key: 'w', className: 'qp-num', type: 'number', min: 10, max: 100, step: 1, value: width,
          onChange: (event) => {
            const next = Number(event.target.value)
            setWidth(Number.isFinite(next) ? next : 0)
          },
        }),
        jsx('span', { key: 'mm', className: 'qp-hint', children: 'mm' }),
        jsx('div', { key: 'p', className: 'qp-row', children: WIDTH_PRESETS.map((preset) =>
          jsx('button', {
            key: 'w' + preset,
            className: 'qp-chip' + (Number(width) === preset ? ' qp-chip-on' : ''),
            onClick: () => setWidth(preset),
            children: String(preset),
          })) }),
      ] }),
      sealUrls[seal]
        ? jsx('div', { key: 'prev', className: 'qp-row', children: [
          jsx('img', { key: 'img', className: 'qp-seal-thumb', src: sealUrls[seal], alt: seal }),
          jsx('div', { key: 'txt', className: 'qp-hint', children: '这就是要盖上去的章体（按上面填的毫米宽等比缩放，先裁掉透明边）。' }),
        ] })
        : null,
      jsx('div', { key: 'rule', className: 'qp-hint', children: '落点规则：按显示方向逐页挑位置——先排除会压到别人红章的地方，再尽量盖在页面下部（中下角）；下部有二维码或条码就左右让开，一排里挑靠中间、墨迹最少的位置。旋转过的页面按正向落点换算回内部坐标再贴，盖完逐页自检，不对的整份不发布。' }),
    ] }),

    // ---------------------------------------------------------------- 3 开始
    jsx('div', { key: 'c3', className: 'qp-card', children: [
      jsx('div', { key: 'h', className: 'qp-card-head', children: [
        jsx('span', { key: 'n', className: 'qp-step' + (job && job.status === 'done' ? ' qp-step-on' : ''), children: job && job.status === 'done' ? '✓' : '3' }),
        jsx('span', { key: 't', className: 'qp-card-title', children: '开始' }),
      ] }),
      jsx('div', { key: 'r', className: 'qp-row', children: [
        jsx(Picker, {
          key: 's', value: stage, minWidth: 340,
          options: STAGES.map((item) => ({ value: item.id, label: item.label })),
          onChange: (next) => setStage(next),
        }),
        jsx('button', {
          key: 'b', className: 'qp-btn qp-btn-primary',
          disabled: running || !seal, onClick: start,
          children: running ? '正在跑…' : '开始',
        }),
        running
          ? jsx('span', { key: 'p', className: 'qp-hint', children: (PHASE_TEXT[job.phase] || job.phase || '') + ' ' + done + '/' + (total || '?') })
          : null,
      ] }),
      actionError ? jsx('div', { key: 'e', className: 'qp-err', children: actionError }) : null,
      notice && !result ? jsx('div', { key: 'n', className: 'qp-hint', children: notice }) : null,

      (running || (job && (job.status === 'done' || job.status === 'error')))
        ? jsx('div', { key: 'prog', children: [
          jsx('div', { key: 'bar', className: 'qp-bar', children: jsx('i', { className: 'qp-bar-in', style: { width: percent + '%' } }) }),
          jsx('div', { key: 'txt', className: 'qp-hint', style: { marginTop: 6 }, children: job && job.status === 'running'
            ? ((PHASE_TEXT[job.phase] || job.phase || '') + '：' + done + '/' + (total || '?') + (job.current ? ' · 当前 ' + job.current : ''))
            : (job && job.status === 'done' ? '跑完了' : '出错了') }),
        ] })
        : null,

      job && job.status === 'error'
        ? jsx('details', { key: 'fail', className: 'qp-details', children: [
          jsx('summary', { key: 's', className: 'qp-err', children: '出错信息' }),
          jsx('ul', { key: 'u', children: [
            ...(job.notes || []).slice(-20).map((line, index) => jsx('li', { key: 'n' + index, children: line })),
            job.error ? jsx('li', { key: 'err', children: job.error }) : null,
          ] }),
        ] })
        : null,

      result
        ? jsx('div', { key: 'res', children: [
          jsx('div', { key: 'k1', className: 'qp-kv', children: [jsx('span', { children: '批次' }), jsx('span', { className: 'qp-mono', children: result.batch || '' })] }),
          jsx('div', { key: 'k2', className: 'qp-kv', children: [jsx('span', { children: '合并' }), jsx('span', { children: (result.merged_ok || 0) + ' 个，共 ' + (result.total_pages || 0) + ' 页' })] }),
          jsx('div', { key: 'k3', className: 'qp-kv', children: [jsx('span', { children: '盖章' }), jsx('span', { children: (result.stamped_ok || 0) + ' 个' })] }),
          jsx('div', { key: 'k4', className: 'qp-kv', children: [jsx('span', { children: '用时' }), jsx('span', { children: (result.elapsed_seconds || 0) + ' 秒' })] }),
          (result.stamped_failed || []).length
            ? jsx('details', { key: 'sf', className: 'qp-details', children: [
              jsx('summary', { key: 's', className: 'qp-warn', children: '有 ' + result.stamped_failed.length + ' 个没盖成（点开看原因）' }),
              jsx('ul', { key: 'u', children: result.stamped_failed.map((item, index) =>
                jsx('li', { key: 'i' + index, children: item.product + '：' + item.reason })) }),
            ] })
            : jsx('div', { key: 'sok', className: 'qp-hint qp-ok', children: '这一批没有卡住的。' }),
          (result.merged_failed || []).length
            ? jsx('details', { key: 'mf', className: 'qp-details', children: [
              jsx('summary', { key: 's', className: 'qp-warn', children: '有 ' + result.merged_failed.length + ' 个没合并成（点开看原因）' }),
              jsx('ul', { key: 'u', children: result.merged_failed.map((item, index) =>
                jsx('li', { key: 'i' + index, children: item.product + '：' + item.reason })) }),
            ] })
            : null,
          (result.archived || []).length
            ? jsx('div', { key: 'ar', children: [
              jsx('div', { key: 'l', className: 'qp-hint', children: '已归档到：' }),
              jsx('ul', { key: 'u', className: 'qp-list', children: result.archived.map((target, index) =>
                jsx('li', { key: 'i' + index, className: 'qp-item', children: [
                  jsx('span', { key: 'p', className: 'qp-mono qp-item-main', children: target }),
                  jsx('button', { key: 'b', className: 'qp-btn qp-btn-sm', onClick: () => reveal(target), children: '打开' }),
                ] })) }),
            ] })
            : null,
        ] })
        : null,
    ] }),

    // ---------------------------------------------------------------- 替换
    jsx(ReplaceCard, { key: 'c5', ctx, workspace: (state && state.workspace) || '', onChanged: reload }),

    // ---------------------------------------------------------------- 归档批次
    jsx('div', { key: 'c4', className: 'qp-card', children: [
      jsx('div', { key: 'h', className: 'qp-card-head', children: [
        jsx('span', { key: 't', className: 'qp-card-title', children: '归档里最近的产品' }),
        jsx('div', { key: 'g', style: { flex: 1 } }),
        jsx('button', { key: 'r', className: 'qp-btn qp-btn-sm', onClick: reload, children: '刷新' }),
      ] }),
      batches.length
        ? jsx('ul', { key: 'l', className: 'qp-list', children: batches.map((item) =>
          jsx('li', { key: item.product, className: 'qp-item', children: [
            jsx('div', { key: 'm', className: 'qp-item-main', children: [
              jsx('div', { key: 'b', className: 'qp-mono', children: item.product }),
              jsx('div', { key: 's', className: 'qp-item-sub', children: (item.merged ? '合并件' : '无合并件') + ' · 盖章：' + ((item.seals && item.seals.length) ? item.seals.join('、') : '无') }),
            ] }),
            jsx('button', { key: 'o', className: 'qp-btn qp-btn-sm', onClick: () => reveal(item.path), children: '打开' }),
          ] })) })
        : jsx('div', { key: 'e', className: 'qp-hint', children: state ? '归档里还没有产品。' : '读取中…' }),
      jsx('div', { key: 'ws', className: 'qp-hint', children: [
        '工作区：',
        jsx('span', { key: 'p', className: 'qp-mono', children: (state && state.workspace) || '—' }),
        state && state.workspace
          ? jsx('button', { key: 'b', className: 'qp-btn qp-btn-sm', style: { marginLeft: 10 }, onClick: () => reveal(state.workspace), children: '打开' })
          : null,
      ] }),
    ] }),

    browser
      ? jsx(FolderBrowser, {
        key: 'fb', ctx, initial: (sourceDir || '').trim(),
        onClose: () => setBrowser(false),
        onPick: (picked) => { setSourceDir(picked); setBrowser(false) },
      })
      : null,

    sealDlg
      ? jsx(SealDialog, {
        key: 'dlg', ctx, seals, current: seal, urls: sealUrls,
        onClose: () => setSealDlg(false),
        onChanged: (change) => {
          if (change && change.seal) setSeal(change.seal)
          reload()
        },
      })
      : null,
  ] })
}

// --------------------------------------------------------------- 印章管理

function SealDialog({ ctx, seals, current, urls, onClose, onChanged }) {
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const [note, setNote] = useState('')
  const fileRef = useRef(null)

  const setDefault = async (name) => {
    setBusy(name)
    setError('')
    try {
      const r = await call(ctx, '/seal-default', { method: 'POST', body: { name, sealWidthMm: 40 } })
      if (r && r.ok === false) setError(r.error || '设置失败')
      else { setNote('已把「' + name + '」设为默认印章'); onChanged({ seal: name }) }
    } catch (err) {
      setError(errorText(err))
    } finally {
      setBusy('')
    }
  }

  const remove = async (name) => {
    setBusy(name)
    setError('')
    try {
      const r = await call(ctx, '/seal-delete', { method: 'POST', body: { name } })
      if (r && r.ok === false) setError(r.error || '删除失败')
      else { setNote('已移出印章库：' + name + '（在 系统数据\\seals\\_已移除 里可以找回）'); onChanged({}) }
    } catch (err) {
      setError(errorText(err))
    } finally {
      setBusy('')
    }
  }

  const onFile = async (event) => {
    const file = event.target.files && event.target.files[0]
    event.target.value = ''
    if (!file) return
    setBusy('upload')
    setError('')
    try {
      const dataUrl = await new Promise((resolve, reject) => {
        const reader = new FileReader()
        reader.onload = () => resolve(String(reader.result || ''))
        reader.onerror = () => reject(new Error('读图片失败'))
        reader.readAsDataURL(file)
      })
      const r = await call(ctx, '/seal-add', {
        method: 'POST',
        body: { name: file.name.replace(/\.[^.]+$/, ''), data: dataUrl },
        timeoutMs: 120000,
      })
      if (r && r.ok === false) setError(r.error || '添加失败')
      else { setNote('已加进印章库：' + (r.added ? r.added.name : '')); onChanged({ seal: r.added && r.added.name }) }
    } catch (err) {
      setError(errorText(err))
    } finally {
      setBusy('')
    }
  }

  return jsx('div', { className: 'qp-mask', onClick: (event) => { if (event.target === event.currentTarget) onClose() }, children:
    jsx('div', { className: 'qp-dialog', children: [
      jsx('div', { key: 'h', className: 'qp-dialog-head', children: [
        jsx('span', { key: 't', className: 'qp-card-title', children: '印章管理' }),
        jsx('div', { key: 'g', style: { flex: 1 } }),
        jsx('button', { key: 'c', className: 'qp-btn qp-btn-sm', onClick: onClose, children: '关闭' }),
      ] }),
      jsx('div', { key: 'd', className: 'qp-hint', children: '印章库就是工作区的 系统数据\\seals 文件夹，这里加/删的就是那里面的图片。' }),
      error ? jsx('div', { key: 'e', className: 'qp-err', children: error }) : null,
      note ? jsx('div', { key: 'n', className: 'qp-hint qp-ok', children: note }) : null,
      seals.length
        ? jsx('ul', { key: 'l', className: 'qp-list', children: seals.map((item) =>
          jsx('li', { key: item.name, className: 'qp-item', children: [
            urls[item.name]
              ? jsx('img', { key: 'i', className: 'qp-seal-thumb-sm', src: urls[item.name], alt: item.name })
              : jsx('div', { key: 'i', className: 'qp-seal-thumb-sm' }),
            jsx('div', { key: 'm', className: 'qp-item-main', children: [
              jsx('div', { key: 'n', children: [
                item.name,
                item.name === current
                  ? jsx('span', { key: 'b', className: 'qp-badge qp-badge-ok', style: { marginLeft: 8 }, children: '当前' })
                  : null,
              ] }),
              jsx('div', { key: 'f', className: 'qp-item-sub qp-mono', children: item.file }),
            ] }),
            jsx('button', {
              key: 'd', className: 'qp-btn qp-btn-sm', disabled: busy === item.name,
              onClick: () => setDefault(item.name), children: '设为默认',
            }),
            jsx('button', {
              key: 'x', className: 'qp-btn qp-btn-sm', disabled: busy === item.name,
              onClick: () => remove(item.name), children: '移除',
            }),
          ] })) })
        : jsx('div', { key: 'e', className: 'qp-hint', children: '印章库还是空的，先加一枚。' }),
      jsx('div', { key: 'add', className: 'qp-row', children: [
        jsx('input', {
          key: 'f', ref: fileRef, type: 'file', accept: 'image/png,image/jpeg,image/webp,image/bmp',
          className: 'qp-hidden', onChange: onFile,
        }),
        jsx('button', {
          key: 'b', className: 'qp-btn', disabled: busy === 'upload',
          onClick: () => { if (fileRef.current) fileRef.current.click() },
          children: busy === 'upload' ? '上传中…' : '添加印章图片…',
        }),
        jsx('span', { key: 'h', className: 'qp-hint', children: '建议透明底 PNG，章体主体撑满画布。' }),
      ] }),
    ] }),
  })
}

export default {
  id: ID,
  name: '资质流水线',
  defaultEnabled: true,
  register(ctx) {
    ctx.register({ id: 'qp-page', area: ROUTES_AREA, data: { path: ROUTE }, render: () => jsx(Page, { ctx }) })
    ctx.register({ id: 'qp-nav', area: SIDEBAR_NAV_AREA, data: { path: ROUTE, label: '资质流水线', codicon: 'shield' } })
    ctx.register({
      id: 'qp-cmd', area: PALETTE_AREA,
      data: { id: 'qual-pipeline.open', title: '资质流水线：打开合并盖章页', run: () => host.navigate(ROUTE) },
    })
  },
}
