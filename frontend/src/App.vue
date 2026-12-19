<script setup lang="ts">
import Dialog from './components/ui/Dialog.vue'
import CodeRemoval from './components/CodeRemoval.vue'
import { TabsRoot, TabsList, TabsTrigger, TabsContent, DropdownMenuRoot, DropdownMenuTrigger, DropdownMenuPortal, DropdownMenuContent, DropdownMenuItem } from 'reka-ui'
import { computed, ref, onMounted, onUnmounted, watch } from 'vue'
import { PanelLeft, Layers3, Download, FolderOpen, History, Link2, RefreshCw, Settings, Palette, Plus, Search, ChevronDown, ChevronLeft, ChevronRight, X, Activity, ListFilter, MoreHorizontal, Play, Square, RotateCcw, Trash2, Sun, Moon, Monitor, FileVideo, Menu, Check, AlertCircle, Terminal, SlidersHorizontal } from 'lucide-vue-next'
import { useVueTable, getCoreRowModel, getPaginationRowModel } from '@tanstack/vue-table'
import { demoEnabled } from './demo'
import { api, statusNames, type Task } from './api'
import { useDownloads } from './store'

const store = useDownloads()
type Page = 'tasks'|'files'|'history'|'hardlinks'|'removal'|'settings'|'appearance'
const pages: {id: Page; label: string; icon: any; group: string}[] = [
  {id:'tasks',label:'下载任务',icon:Download,group:'下载管理'},
  {id:'files',label:'已下载文件',icon:FolderOpen,group:'下载管理'},
  {id:'history',label:'下载历史',icon:History,group:'下载管理'},
  {id:'hardlinks',label:'硬链接管理',icon:Link2,group:'资源管理'},
  {id:'removal',label:'番号删除',icon:Trash2,group:'资源管理'},
  {id:'settings',label:'系统设置',icon:Settings,group:'系统'},
  {id:'appearance',label:'外观',icon:Palette,group:'系统'}
]
function currentPage(): Page {
  const hash = location.hash.slice(1)
  return pages.some(p => p.id === hash) ? hash as Page : 'tasks'
}
const page = ref<Page>(currentPage())
const collapsed = ref(localStorage.getItem('mt-collapsed') === 'true')
const mobileNav = ref(false)
const theme = ref(localStorage.getItem('mt-theme') || 'system')
const density = ref(localStorage.getItem('mt-density') || 'comfortable')
const systemDark = window.matchMedia('(prefers-color-scheme: dark)')
function applyTheme() {
  document.documentElement.dataset.theme = theme.value === 'dark' || (theme.value === 'system' && systemDark.matches) ? 'dark' : 'light'
  document.documentElement.dataset.density = density.value
}
watch([theme,density], () => { localStorage.setItem('mt-theme',theme.value); localStorage.setItem('mt-density',density.value); applyTheme() })
watch(collapsed, v => localStorage.setItem('mt-collapsed',String(v)))
function navigate(p: Page) { location.hash = p; page.value = p; mobileNav.value = false; query.value = ''; selected.value = null }
function hashChange() { page.value = currentPage(); selected.value = null }
function displayDate(value: string) {
  if (!value) return '—'
  const date = new Date(value)
  return Number.isNaN(date.valueOf()) ? value : date.toLocaleString('zh-CN', { hour12:false })
}
const title = computed(() => pages.find(p => p.id === page.value)?.label)
const query = ref('')
const filter = ref('all')
const sourceFilter = ref('all')
const sort = ref('newest')
const selected = ref<string|null>(null)
const currentTask = computed(() => store.tasks.find(t => t.id === selected.value))
const activeCount = computed(() => store.tasks.filter(t => t.status === 'running' || t.status === 'processing').length)
const statuses = ['all','running','processing','queued','completed','failed','cancelled']
const statusLabel = (s: string) => statusNames[s] || s
const sourceNames = computed(() => [...new Set(store.tasks.map(t => t.source).filter(Boolean))])
const filteredTasks = computed(() => {
  let list = store.tasks.filter(t => {
    if (page.value === 'history' && !['completed','failed','cancelled'].includes(t.status)) return false
    return (filter.value === 'all' || t.status === filter.value) &&
      (sourceFilter.value === 'all' || t.source === sourceFilter.value) &&
      (t.title || t.filename || t.url || '').toLowerCase().includes(query.value.toLowerCase())
  })
  if (sort.value === 'name') list = [...list].sort((a,b) => (a.title || '').localeCompare(b.title || ''))
  else list = [...list].sort((a,b) => sort.value === 'oldest' ? (a.created_at || '').localeCompare(b.created_at || '') : (b.created_at || '').localeCompare(a.created_at || ''))
  return list
})
const pagination = ref({pageIndex:0,pageSize:20})
const rowSelection = ref<Record<string,boolean>>({})
const table = useVueTable({
  autoResetPageIndex: false,
  get data() { return filteredTasks.value },
  columns: [{accessorKey:'title'}],
  getRowId: row => row.id,
  state: { get pagination() { return pagination.value }, get rowSelection() { return rowSelection.value } },
  onPaginationChange: updater => { pagination.value = typeof updater === 'function' ? updater(pagination.value) : updater },
  onRowSelectionChange: updater => { rowSelection.value = typeof updater === 'function' ? updater(rowSelection.value) : updater },
  getCoreRowModel: getCoreRowModel(),
  getPaginationRowModel: getPaginationRowModel()
})
const visibleTasks = computed(() => table.getRowModel().rows.map(r => r.original))
watch(() => filteredTasks.value.length, n => {
  const last = Math.max(0, Math.ceil(n / pagination.value.pageSize)-1)
  if (pagination.value.pageIndex > last) table.setPageIndex(last)
})
watch([query,filter,sourceFilter,sort,page], () => { pagination.value = {pageIndex:0,pageSize:20}; rowSelection.value = {} })
async function bulkAction(action: 'cancel'|'retry'|'delete') {
  const selectedTasks = store.tasks.filter(t => rowSelection.value[t.id])
  const eligible = selectedTasks.filter(t => action === 'cancel' ? ['queued','running','processing'].includes(t.status) : action === 'retry' ? ['failed','cancelled'].includes(t.status) : ['completed','failed','cancelled'].includes(t.status))
  if (!eligible.length) { notify('所选任务没有可执行此操作的记录'); return }
  if (!confirm(`对 ${eligible.length} 个适用任务执行此操作？删除仅移除任务记录。`)) return
  await run(async () => {
    for (const t of eligible) await api('/tasks/'+encodeURIComponent(t.id)+(action === 'delete' ? '' : '/'+action), action === 'delete' ? 'DELETE' : 'POST')
    rowSelection.value = {}; await store.refresh(); notify('批量操作已完成')
  })
}
const notice = ref('')
let timer: ReturnType<typeof setTimeout>
function notify(message: string) { notice.value = message; clearTimeout(timer); timer = setTimeout(() => { notice.value = '' }, 4000) }
async function run(action: () => Promise<void>) { try { await action() } catch(e) { notify(e instanceof Error ? e.message : String(e)) } }
const modal = ref(false)
const links = ref('')
const standardFormats = ['bestvideo+bestaudio/best','best','bestaudio/best']
const storedFormat = localStorage.getItem('mt-format') || ''
const format = ref(standardFormats.includes(storedFormat) ? storedFormat : standardFormats[0])
watch(format, v => { if (standardFormats.includes(v)) localStorage.setItem('mt-format',v) })
const outputTemplate = ref(localStorage.getItem('mt-template') || '%(title).200B [%(id)s].%(ext)s')
watch(outputTemplate, v => localStorage.setItem('mt-template',v))
const proxy = ref<boolean | undefined>(localStorage.getItem('mt-proxy') === null ? undefined : localStorage.getItem('mt-proxy') === 'true')
const cookies = ref(localStorage.getItem('mt-cookies') === 'true')
watch(cookies, value => localStorage.setItem('mt-cookies',String(value)))
function rememberProxy(event: Event) {
  localStorage.setItem('mt-proxy',String((event.target as HTMLInputElement).checked))
}
function syncDefaultProxy(cfg:Record<string,any>) {
  if (localStorage.getItem('mt-proxy') === null) proxy.value = Boolean(cfg.download_proxy_configured)
}
const showThumbnail = ref(false)
const parsed = ref<{title:string; thumbnail?:string; formats:{id:string;label:string}[]}|null>(null)
watch(links, () => {
  if (parsed.value?.formats.some(f => f.id === format.value) && !standardFormats.includes(format.value)) format.value = standardFormats[0]
  parsed.value = null
})
const busy = ref(false)
const advanced = ref(false)
function newDownload() {
  if (!standardFormats.includes(format.value)) format.value = standardFormats[0]
  modal.value = true; parsed.value = null; showThumbnail.value = false
}
async function parseLink() {
  const url = links.value.trim().split(/\s+/)[0]
  if (!url) { notify('请先输入链接'); return }
  await run(async () => { busy.value = true; try { parsed.value = await api('/parse','POST',{url,proxy:proxy.value,cookies:cookies.value}) } finally { busy.value = false } })
}
async function submit() {
  const urls = links.value.trim().split(/\s+/).filter(Boolean)
  if (urls.length > 1 && !standardFormats.includes(format.value)) { notify('批量下载请选择通用格式'); return }
  if (!urls.length) { notify('请先输入下载链接'); return }
  await run(async () => {
    busy.value = true
    try {
      const result = await api('/tasks','POST',{urls,format:format.value,outputTemplate:outputTemplate.value,proxy:proxy.value,cookies:cookies.value})
      modal.value = false; links.value = ''; filter.value = 'all'; navigate('tasks')
      await store.refresh(); notify(result.skipped?.length ? `新增 ${result.created.length} 项，已跳过 ${result.skipped.length} 个重复链接` : '下载任务已添加')
    } finally { busy.value = false }
  })
}
async function taskAction(t: Task, action: 'cancel'|'retry'|'delete') {
  if (action === 'delete' && !confirm('删除此任务记录？已下载文件将保留。')) return
  await run(async () => {
    await api('/tasks/'+encodeURIComponent(t.id)+(action === 'delete' ? '' : '/'+action),action === 'delete' ? 'DELETE' : 'POST')
    if (action === 'delete') selected.value = null
    await store.refresh(); notify('操作已完成')
  })
}
const fileSource = ref('all')
const fileSources = computed(() => [...new Set(store.files.map(f => f.source))])
const fileList = computed(() => store.files.filter(f => f.name.toLowerCase().includes(query.value.toLowerCase()) && (fileSource.value === 'all' || f.source === fileSource.value)))
const resources = ref<any>({})
const hardFilter = ref('all')
const hardPage = ref(0)
const hardList = computed(() => (resources.value.packages || []).filter((p:any) => p.name.toLowerCase().includes(query.value.toLowerCase()) && (hardFilter.value === 'all' || p.status === hardFilter.value)))
const hardPageCount = computed(() => Math.max(1, Math.ceil(hardList.value.length / 20)))
const hardVisible = computed(() => hardList.value.slice(hardPage.value*20,hardPage.value*20+20))
watch([query,hardFilter], () => { hardPage.value = 0 })
watch(hardPageCount, n => { if (hardPage.value >= n) hardPage.value = n-1 })
const resourceLoading = ref(false)
const settings = ref<Record<string,any>>({})
const settingsTab = ref('通用')
const settingsTabs = ['通用','下载','Telegram','代理','Cookie','qBittorrent','工具']
const settingFields: Record<string, {key:string;label:string;type?:string}[]> = {
  '通用':[{key:'concurrency',label:'并发下载数',type:'number'}],
  '下载':[],
  'Telegram':[{key:'telegram_enabled',label:'启用 Telegram',type:'checkbox'},{key:'telegram_users',label:'允许的用户 ID（逗号分隔）'},{key:'bot_token',label:'Bot Token',type:'password'},{key:'api_id',label:'API ID',type:'password'},{key:'api_hash',label:'API Hash',type:'password'}],
  '代理':[{key:'telegram_proxy',label:'Telegram 代理',type:'password'},{key:'download_proxy',label:'下载代理',type:'password'},{key:'update_proxy',label:'工具更新代理',type:'password'}],
  'Cookie':[{key:'cookie_file',label:'Cookie 文件路径（例如 /cookies/cookies.txt）',type:'password'}],
  'qBittorrent':[{key:'qb_url',label:'服务地址',type:'password'},{key:'qb_username',label:'用户名',type:'password'},{key:'qb_password',label:'密码',type:'password'}],
  '工具':[]
}
const version = ref('')
async function loadPage() {
  if (page.value === 'hardlinks') {
    resourceLoading.value = true
    await run(async () => { resources.value = await api('/hardlinks') })
    resourceLoading.value = false
  }
  if (page.value === 'settings') {
    await run(async () => { settings.value = await api('/settings'); syncDefaultProxy(settings.value); const v = await api('/ytdlp/version'); version.value = v.version })
  }
}
watch(page, () => { fileSource.value = 'all'; filter.value = 'all'; sourceFilter.value = 'all'; void loadPage() })
async function hardAction(action: string, name?: string) {
  const warnings: Record<string,string> = {confirm:'只补建缺失链接，冲突不会覆盖。',remove:'只移除受管理的目标链接。源文件缺失时可能无法恢复。',restore:'恢复已移除的受管理链接，冲突不会覆盖。'}
  if (action === 'remove' && resources.value.packages.find((p:any) => p.name === name)?.source_present === false) {
    warnings.remove = '源文件已经缺失，移除目标链接可能永久删除唯一副本，无法恢复。'
  }
  if (action !== 'scan' && !confirm(`确认对「${name}」执行操作？
${warnings[action]}`)) return
  await run(async () => {
    await api('/hardlinks/'+action,'POST',name ? {package:name} : {})
    resources.value = await api('/hardlinks'); notify('操作已完成')
  })
}
async function saveSettings() {
  await run(async () => { await api('/settings','PUT',settings.value); settings.value = await api('/settings'); syncDefaultProxy(settings.value); notify('设置已保存，Telegram 配置重启后生效') })
}
async function updateTool() {
  await run(async () => { const v = await api('/ytdlp/update','POST'); version.value = v.version; notify('工具更新完成') })
}
onMounted(() => { applyTheme(); systemDark.addEventListener('change',applyTheme); window.addEventListener('hashchange',hashChange); store.start(); void loadPage(); if (!demoEnabled && page.value !== 'settings') void run(async () => syncDefaultProxy(await api('/settings'))) })
onUnmounted(() => { store.stop(); systemDark.removeEventListener('change',applyTheme); window.removeEventListener('hashchange',hashChange) })
</script>
<template>
  <div class="shell" :class="{ collapsed: collapsed && !mobileNav }">
    <div v-if="mobileNav" class="nav-scrim" @click="mobileNav = false"></div>
    <aside class="sidebar" :class="{ 'mobile-open': mobileNav }">
      <div class="brand">
        <button class="brand-mark" :title="collapsed ? '展开侧边栏' : '折叠侧边栏'" @click="collapsed = !collapsed"><Layers3 :size="23" /></button>
        <div class="brand-name">Media Toolbox<span>媒体管理中心</span></div>
        <button class="icon collapse-btn" title="折叠侧边栏" @click="collapsed = !collapsed"><PanelLeft :size="17" /></button>
      </div>
      <nav aria-label="主导航">
        <template v-for="group in ['下载管理','资源管理','系统']" :key="group">
          <div class="nav-group">{{ group }}</div>
          <button v-for="p in pages.filter(p => p.group === group)" :key="p.id" class="nav-link" :class="{ active: page === p.id }" :title="p.label" :aria-current="page === p.id ? 'page' : undefined" @click="navigate(p.id)">
            <component :is="p.icon" :size="18" /><span>{{ p.label }}</span>
            <b v-if="p.id === 'tasks' && activeCount" class="count">{{ activeCount }}</b>
          </button>
        </template>
      </nav>
      <div class="sidebar-footer"><span class="connection-dot" :class="{ online: store.connected && !demoEnabled }"></span><span>{{ demoEnabled ? '本地演示' : store.connected ? '服务已连接' : '等待连接' }}</span><small>v1.0</small></div>
    </aside>
    <main class="workspace">
      <header class="topbar">
        <button class="icon mobile-menu" aria-label="打开导航" @click="mobileNav = true"><Menu :size="21" /></button>
        <span class="crumb">Media Toolbox <ChevronRight :size="14" /> {{ title }}</span>
        <span v-if="demoEnabled" class="demo-pill">演示模式</span>

      </header>
      <div class="content">
        <div class="page-heading">
          <div><div class="eyebrow">{{ pages.find(p => p.id === page)?.group }}</div><h1>{{ title }}</h1>
            <p v-if="page === 'tasks'">查看和管理所有下载任务的实时进度。</p>
            <p v-else-if="page === 'files'">浏览已保存的下载文件。</p>
            <p v-else-if="page === 'history'">查看已结束任务及其执行结果。</p>
            <p v-else-if="page === 'hardlinks'">扫描源目录，管理硬链接及恢复记录。</p>
            <p v-else-if="page === 'removal'">核对番号对应的 QB 任务、硬链接和媒体信息后删除。</p>
            <p v-else-if="page === 'settings'">管理下载、代理和服务连接。</p>
            <p v-else>调整界面主题和显示密度。</p>
          </div>
          <button v-if="page === 'tasks' || page === 'history'" class="primary" @click="newDownload"><Plus :size="18" /> 新建下载</button>
          <button v-if="page === 'hardlinks'" class="primary" :disabled="resourceLoading" @click="hardAction('scan')"><RefreshCw :size="16" /> 扫描目录</button>
        </div>
        <div v-if="store.error" class="error-banner"><AlertCircle :size="17" /> {{ store.error }} <button class="secondary" @click="store.refresh()">重试</button></div>
        <template v-if="page === 'tasks' || page === 'history'">
          <div class="tabs" role="tablist" v-if="page === 'tasks'">
            <button v-for="s in statuses" :key="s" role="tab" :aria-selected="filter === s" :class="{selected:filter === s}" @click="filter = s">
              {{ s === 'all' ? '全部' : statusLabel(s) }} <span>{{ s === 'all' ? store.tasks.length : store.tasks.filter(t => t.status === s).length }}</span>
            </button>
          </div>
          <div class="toolbar">
            <label class="searchbox"><Search :size="17" /><input v-model="query" placeholder="搜索任务名称..." /></label>
            <div class="toolbar-actions">
              <label class="select-wrap"><ListFilter :size="16" /><select v-model="sourceFilter" aria-label="来源筛选"><option value="all">所有来源</option><option v-for="s in sourceNames" :key="s">{{ s }}</option></select><ChevronDown :size="14" /></label>
              <label class="select-wrap"><select v-model="sort" aria-label="任务排序"><option value="newest">最新创建</option><option value="oldest">最早创建</option><option value="name">名称排序</option></select><ChevronDown :size="14" /></label>
              <button class="icon bordered" title="刷新任务" @click="store.refresh()"><RefreshCw :size="16" /></button>
            </div>
          </div>
          <div v-if="Object.values(rowSelection).some(Boolean)" class="bulk-bar">
            <strong>已选择 {{ Object.values(rowSelection).filter(Boolean).length }} 项</strong>
            <button class="secondary" @click="bulkAction('cancel')">取消下载</button>
            <button class="secondary" @click="bulkAction('retry')">重试</button>
            <button class="secondary danger" @click="bulkAction('delete')">删除记录</button>
            <button class="secondary" @click="rowSelection = {}">清除选择</button>
          </div>
          <div class="table-card">
            <div class="table-head task-grid"><span><input type="checkbox" aria-label="选择当前页" :checked="visibleTasks.length > 0 && visibleTasks.every(t => rowSelection[t.id])" @change="visibleTasks.forEach(t => rowSelection[t.id] = ($event.target as HTMLInputElement).checked)" /> 名称</span><span>状态</span><span>进度</span><span>速度</span><span></span></div>
            <div v-for="t in visibleTasks" :key="t.id" class="task-row task-grid" @click="selected = t.id">
              <span class="name-cell"><input type="checkbox" :aria-label="'选择 '+t.title" v-model="rowSelection[t.id]" @click.stop /><span class="file-icon"><FileVideo :size="19" /></span><span class="text-cut"><button class="task-title" @click.stop="selected=t.id">{{ t.title || t.filename || t.url }}</button><small>{{ t.source || '下载' }} · {{ t.size || '大小未知' }}</small></span></span>
              <span><span class="badge" :class="t.status"><i></i>{{ statusLabel(t.status) }}</span></span>
              <span class="progress-cell"><span class="progress-track"><i :style="{width: Math.min(100, Math.max(0,t.progress || 0)) + '%'}"></i></span><small>{{ Math.round(t.progress || 0) }}%</small></span>
              <span class="muted">{{ t.speed || '—' }}</span><DropdownMenuRoot>
                <DropdownMenuTrigger class="row-more" aria-label="更多操作" @click.stop><MoreHorizontal :size="18"/></DropdownMenuTrigger>
                <DropdownMenuPortal>
                  <DropdownMenuContent class="row-menu" align="end" :side-offset="5">
                    <DropdownMenuItem @select="selected=t.id">查看详情</DropdownMenuItem>
                    <DropdownMenuItem v-if="['failed','cancelled'].includes(t.status)" @select="taskAction(t,'retry')">重试</DropdownMenuItem>
                    <DropdownMenuItem v-if="['queued','running','processing'].includes(t.status)" @select="taskAction(t,'cancel')">取消下载</DropdownMenuItem>
                    <DropdownMenuItem v-else class="danger" @select="taskAction(t,'delete')">删除记录</DropdownMenuItem>
                  </DropdownMenuContent>
                </DropdownMenuPortal>
              </DropdownMenuRoot>
            </div>
            <div v-if="!filteredTasks.length && !store.error" class="empty"><Download :size="30" /><strong>暂无下载任务</strong><span>添加链接后，任务会显示在这里。</span><button class="secondary" @click="newDownload"><Plus :size="16" /> 新建下载</button></div>
            <div class="table-footer"><span>共 {{ filteredTasks.length }} 个任务</span><div class="pagination"><button class="icon" :disabled="!table.getCanPreviousPage()" aria-label="上一页" @click="table.previousPage()"><ChevronLeft :size="16" /></button><span>{{ pagination.pageIndex + 1 }} / {{ Math.max(1,table.getPageCount()) }}</span><button class="icon" :disabled="!table.getCanNextPage()" aria-label="下一页" @click="table.nextPage()"><ChevronRight :size="16" /></button></div></div>
          </div>
        </template>
        <template v-else-if="page === 'files'">
          <div class="toolbar"><label class="searchbox"><Search :size="17" /><input v-model="query" placeholder="搜索文件..." /></label><div class="toolbar-actions"><label class="select-wrap"><select v-model="fileSource" aria-label="文件来源"><option value="all">所有来源</option><option v-for="s in fileSources" :key="s">{{ s }}</option></select><ChevronDown :size="14" /></label><button class="secondary" @click="store.refresh()"><RefreshCw :size="16" /> 刷新</button></div></div>
          <div class="table-card"><div class="simple-row" v-for="f in fileList" :key="f.name"><FileVideo :size="19" /><strong>{{ f.name }}</strong><span class="muted">{{ f.source }} · {{ f.size }} · {{ displayDate(f.mtime) }}</span></div><div v-if="!fileList.length" class="empty"><FolderOpen :size="30" /><strong>暂无文件</strong></div></div>
        </template>
        <template v-else-if="page === 'hardlinks'">
          <div class="toolbar"><label class="searchbox"><Search :size="17" /><input v-model="query" placeholder="搜索资源..." /></label>
            <label class="select-wrap"><select v-model="hardFilter" aria-label="链接状态"><option value="all">所有状态</option><option>已建链</option><option>未建链</option></select><ChevronDown :size="14" /></label></div>
          <div class="table-card">
            <div v-for="p in hardVisible" :key="p.name" class="resource-row">
              <div class="text-cut"><strong>{{ p.name }}</strong><small v-if="p.size">{{ (p.size/1048576).toFixed(1) }} MiB · 冲突 {{ p.conflicts }} · {{ p.source_present ? '源文件完整' : '源文件缺失' }}</small><small>{{ p.status }} · {{ p.file_count ?? p.total ?? '' }} {{ p.file_count || p.total ? '个文件' : '' }}</small></div>
              <div class="toolbar-actions"><button v-if="p.pending" class="secondary" @click="hardAction('confirm',p.name)">建链</button><button v-if="p.removed" class="secondary" @click="hardAction('restore',p.name)">恢复</button><button v-if="p.linked" class="secondary danger" @click="hardAction('remove',p.name)">移除</button></div>
            </div>
            <div v-if="!hardList.length" class="empty"><Link2 :size="30" /><strong>暂无匹配资源</strong><span>可调整筛选或扫描目录。</span></div>
            <div class="table-footer"><span>共 {{ hardList.length }} 项</span><div class="pagination"><button class="icon" :disabled="hardPage === 0" @click="hardPage--" aria-label="上一页"><ChevronLeft :size="16" /></button>{{ hardPage+1 }} / {{ hardPageCount }}<button class="icon" :disabled="hardPage+1 >= hardPageCount" @click="hardPage++" aria-label="下一页"><ChevronRight :size="16" /></button></div></div>
          </div>
        </template>
        <CodeRemoval v-else-if="page === 'removal'" />
        <template v-else-if="page === 'settings'">
          <div class="settings-layout">
            <div class="settings-nav"><button v-for="s in settingsTabs" :key="s" :class="{active:settingsTab === s}" @click="settingsTab = s">{{ s }}</button></div>
            <div class="panel"><h2>{{ settingsTab }}设置</h2>
              <template v-if="settingsTab !== '工具'">
                <p v-if="settingsTab === 'Telegram'">Telegram 配置在服务重启后生效。</p>
                <p v-if="['代理','Cookie','qBittorrent'].includes(settingsTab)">已配置的敏感信息不会回显，留空保留原值。</p>
                <label v-for="f in settingFields[settingsTab]" :key="f.key" class="field">
                  <span>{{ f.label }} <small v-if="settings[f.key+'_configured']">已配置</small></span>
                  <input v-if="f.type === 'checkbox'" type="checkbox" v-model="settings[f.key]" />
                  <input v-else :type="f.type || 'text'" v-model="settings[f.key]" :placeholder="settings[f.key+'_configured'] ? '已配置，留空保留' : ''" autocomplete="off" />
                </label>
                <div v-if="settingsTab === '下载'">
                  <label class="field">默认格式<select v-model="format"><option value="bestvideo+bestaudio/best">最佳视频 + 音频</option><option value="best">最佳单文件</option><option value="bestaudio/best">仅音频</option></select></label>
                  <label class="field">文件命名模板<input v-model="outputTemplate" /></label>
                  <label class="check"><input type="checkbox" v-model="proxy" @change="rememberProxy"/>使用下载代理</label>
                  <label class="check"><input type="checkbox" v-model="cookies"/>使用已配置 Cookie</label>
                  <p>默认选项自动保存在此浏览器中。</p>
                </div>
                <button v-if="settingsTab !== '下载'" class="primary" @click="saveSettings"><Check :size="16" /> 保存设置</button>
              </template>
              <template v-else><p>yt-dlp 当前版本 {{ version || '未知' }}</p><button class="secondary" @click="run(async () => { const v = await api('/ytdlp/version'); version = v.version; notify('版本检查完成') })">检查版本</button> <button class="primary" @click="updateTool">更新 yt-dlp</button></template>
            </div>
          </div>
        </template>
        <template v-else-if="page === 'appearance'">
          <div class="panel"><h2>主题</h2><p>选择界面颜色模式。</p><div class="theme-options">
            <button v-for="t in [{id:'light',label:'浅色',icon:Sun},{id:'dark',label:'深色',icon:Moon},{id:'system',label:'跟随系统',icon:Monitor}]" :key="t.id" class="theme-option" :class="{chosen:theme === t.id}" @click="theme = t.id"><component :is="t.icon" :size="22" />{{ t.label }}</button>
          </div></div>
          <div class="panel"><h2>界面密度</h2><div class="theme-options"><button v-for="d in [{id:'comfortable',label:'舒适'},{id:'compact',label:'紧凑'}]" :key="d.id" class="theme-option" :class="{chosen:density === d.id}" @click="density = d.id">{{ d.label }}</button></div></div>
        </template>
      </div>
    </main>
    <Dialog v-if="modal" title="新建下载" @close="modal = false">
        <form @submit.prevent="submit">
          <label class="field"><span>下载链接</span><textarea v-model="links" rows="4" placeholder="每行输入一个链接" required></textarea></label>
          <button type="button" class="secondary" :disabled="busy || !links.trim()" @click="parseLink"><Search :size="16" /> 解析首个链接</button>
          <div v-if="parsed" class="parsed"><strong>{{ parsed.title }}</strong>
            <label v-if="parsed.thumbnail" class="check"><input v-model="showThumbnail" type="checkbox" /> 显示视频封面</label>
            <img v-if="showThumbnail && parsed.thumbnail?.startsWith('https://')" :src="parsed.thumbnail" class="thumbnail" alt="视频封面" referrerpolicy="no-referrer" />
            <label class="field"><span>可用画质</span><select v-model="format"><option value="bestvideo+bestaudio/best">最佳视频 + 音频</option><option v-for="f in parsed.formats" :key="f.id" :value="f.id">{{ f.label }}</option></select></label></div>
          <label class="field"><span>下载格式</span><select v-model="format"><option value="bestvideo+bestaudio/best">最佳视频 + 音频</option><option value="best">最佳单文件</option><option value="bestaudio/best">仅音频</option><option v-if="parsed?.formats.some(f => f.id === format)" :value="format">已选画质 {{ format }}</option></select></label>
          <button type="button" class="disclosure" @click="advanced = !advanced"><SlidersHorizontal :size="16" /> 高级选项 <ChevronDown :size="15" /></button>
          <div v-if="advanced" class="advanced">
            <label class="field"><span>输出模板</span><input v-model="outputTemplate" /></label>
            <label class="check"><input type="checkbox" v-model="proxy" @change="rememberProxy" /> 使用下载代理</label>
            <label class="check"><input type="checkbox" v-model="cookies" /> 使用已配置 Cookie</label>
          </div>
          <div class="dialog-footer"><button type="button" class="secondary" @click="modal = false">取消</button><button class="primary" :disabled="busy"><Play :size="16" /> {{ busy ? '处理中' : '开始下载' }}</button></div>
        </form>
    </Dialog>
    <Dialog v-if="currentTask" title="任务详情" drawer @close="selected = null">
        <h3 class="break">{{ currentTask.title || currentTask.filename || currentTask.url }}</h3>
        <span class="badge" :class="currentTask.status"><i></i>{{ statusLabel(currentTask.status) }}</span>
        <div class="detail-progress"><span class="progress-track"><i :style="{width:(currentTask.progress || 0)+'%'}"></i></span><strong>{{ Math.round(currentTask.progress || 0) }}%</strong></div>
        <p v-if="currentTask.error" class="error-banner">{{ currentTask.error }}</p>
        <TabsRoot default-value="overview">
          <TabsList class="tabs detail-tabs" aria-label="任务详情">
            <TabsTrigger value="overview">概览</TabsTrigger>
            <TabsTrigger value="log">执行日志</TabsTrigger>
            <TabsTrigger value="files">文件</TabsTrigger>
          </TabsList>
          <TabsContent value="overview">
        <dl><dt>来源</dt><dd>{{ currentTask.source || '—' }}</dd><dt>速度</dt><dd>{{ currentTask.speed || '—' }}</dd><dt>剩余时间</dt><dd>{{ currentTask.eta || '—' }}</dd><dt>文件大小</dt><dd>{{ currentTask.size || '—' }}</dd><dt>创建时间</dt><dd>{{ displayDate(currentTask.created_at) }}</dd><dt>格式</dt><dd>{{ currentTask.format || '原始文件' }}</dd></dl>
        <h3><Activity :size="17" /> 执行状态</h3>
        <div class="stage-list">
          <span><Check :size="14" /> 已创建</span>
          <span :class="{stageActive:['running','processing','completed'].includes(currentTask.status)}"><Activity :size="14" /> 下载</span>
          <span :class="{stageActive:currentTask.status === 'processing'}"><RefreshCw :size="14" /> 处理中</span>
          <span :class="{stageActive:currentTask.status === 'completed'}"><Check :size="14" /> 完成</span>
        </div>
          </TabsContent>
          <TabsContent value="log">
        <h3><Terminal :size="17" /> 执行日志</h3><pre class="log">{{ (currentTask.log || []).join('\n') || '暂无日志' }}</pre>
          </TabsContent>
          <TabsContent value="files">
            <dl><dt>文件名</dt><dd>{{ currentTask.filename || '尚未生成' }}</dd>
            <dt>目录</dt><dd>{{ currentTask.directory || '—' }}</dd>
            <dt>大小</dt><dd>{{ currentTask.size || '—' }}</dd></dl>
          </TabsContent>
        </TabsRoot>
        <div class="drawer-actions">
          <button v-if="['running','queued','processing'].includes(currentTask.status)" class="secondary danger" @click="taskAction(currentTask,'cancel')"><Square :size="15" /> 取消下载</button>
          <button v-if="['failed','cancelled'].includes(currentTask.status)" class="secondary" @click="taskAction(currentTask,'retry')"><RotateCcw :size="15" /> 重试</button>
          <button v-if="['completed','failed','cancelled'].includes(currentTask.status)" class="secondary danger" @click="taskAction(currentTask,'delete')"><Trash2 :size="15" /> 删除记录</button>
        </div>
    </Dialog>
    <div v-if="notice" class="toast" role="status">{{ notice }}</div>
  </div>
</template>
