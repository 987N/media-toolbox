import type { Task } from './api'
export const demoEnabled = new URLSearchParams(location.search).get('demo') === '1'
const now = Date.now()
const tasks: Task[] = [
  ['旅行片段 01.mp4','Pornhub','running',72,'8.2 MB/s'],
  ['影片合集 02.mp4','Telegram','running',43,'5.1 MB/s'],
  ['Studio recording.mp4','Pornhub','processing',98,'—'],
  ['视频收藏 03.mp4','Pornhub','queued',0,'—'],
  ['长视频下载示例.mp4','直链','completed',100,'—'],
  ['媒体片段 04.mp4','Telegram','failed',15,'—']
].map(([title,source,status,progress,speed],i) => ({
  id:'demo-'+i, title:String(title), source:String(source), status:String(status),
  progress:Number(progress), speed:String(speed), url:'', filename:String(title),
  eta:'01:23', size:'2.4 GB', created_at:new Date(now-i*3600000).toISOString(),
  log:['任务已创建','正在处理下载请求'], format:'best'
}))
const settings: Record<string,unknown> = {concurrency:2,telegram_enabled:false,telegram_users:''}
const packages = [{name:'示例资源 A',status:'未建链',file_count:3,pending:3,linked:0,removed:0},{name:'示例资源 B',status:'已建链',file_count:5,pending:0,linked:5,removed:0}]
export async function demoApi(path:string, method:string, body:any): Promise<any> {
  if(path === '/tasks' && method === 'GET') return {tasks:structuredClone(tasks)}
  if(path === '/tasks' && method === 'POST') {
    for(const url of body.urls) tasks.unshift({id:crypto.randomUUID(),title:url,source:'视频',url,status:'queued',progress:0,speed:'',eta:'',size:'',filename:'',created_at:new Date().toISOString(),log:['任务已创建'],format:body.format})
    return {ok:true}
  }
  if(path.startsWith('/tasks/')) {
    const [, ,id,action] = path.split('/')
    const t = tasks.find(t => t.id === id)
    if(t && method === 'DELETE') tasks.splice(tasks.indexOf(t),1)
    else if(t && action) t.status = action === 'cancel' ? 'cancelled' : 'queued'
    return {ok:true}
  }
  if(path === '/files') return {files:tasks.filter(t=>t.status==='completed').map(t=>({name:t.title,size:t.size,mtime:t.created_at,source:t.source}))}
  if(path === '/parse') return {title:'示例视频',formats:[{id:'best',label:'最佳单文件'},{id:'bestvideo[height<=1080]+bestaudio/best',label:'1080p'}]}
  if(path === '/settings') { if(method === 'PUT') Object.assign(settings,body); return {...settings} }
  if(path.startsWith('/ytdlp/')) return {version:'示例版本'}
  if(path === '/hardlinks') return {packages,source:'/data/R18',target:'/data/R18Link'}
  if(path.startsWith('/hardlinks/')) {
    const p = packages.find(p=>p.name===body?.package)
    if (p) {
      const remove = path.endsWith('/remove')
      Object.assign(p, {status: remove ? '未建链' : '已建链', pending:0, removed:remove?p.file_count:0, linked:remove?0:p.file_count})
    }
    return {ok:true}
  }
  if(path === '/removal/preview') return {code:body.code,review_hash:'demo',enabled:true,directories:['示例/ABC-123'],blocked:[],tasks:[{hash:'demo',name:'示例任务',files:[{path:'示例/视频.mp4',size:1024}]}],links:[{path:'示例/硬链接.mp4',size:1024}],metadata:[{path:'示例/mediainfo.txt',size:100}]}
  if(path === '/removal/execute') return {status:'completed',tasks:1,links:1,metadata:1}
  throw new Error('预览中不支持此操作')
}
