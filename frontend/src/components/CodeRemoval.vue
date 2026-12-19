<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { api } from '../api'

type FileEntry = { path: string; size: number }
type TaskEntry = { hash: string; name: string; files: FileEntry[] }
type Review = { code: string; review_hash: string; enabled: boolean; directories: string[]; blocked: string[]; tasks: TaskEntry[]; links: FileEntry[]; metadata: FileEntry[] }
const code = ref('')
const confirmation = ref('')
const review = ref<Review | null>(null)
const busy = ref(false)
const error = ref('')
const message = ref('')
const normalized = computed(() => code.value.trim().toUpperCase().replaceAll('_', '-'))
const valid = computed(() => /^(?:FC2-PPV-[0-9]{5,9}|[A-Z0-9]{2,12}-[0-9]{2,7}[A-Z]?)$/.test(normalized.value))
const canDelete = computed(() => !!review.value?.enabled && !review.value.blocked.length &&
  !!review.value.review_hash && review.value.code === normalized.value &&
  confirmation.value === normalized.value && !busy.value &&
  !!(review.value.tasks.length || review.value.links.length || review.value.metadata.length || review.value.directories?.length))
watch(code, () => { review.value = null; confirmation.value = ''; message.value = ''; error.value = '' })
async function preview() {
  if (!valid.value || busy.value) return
  const requested = normalized.value
  busy.value = true; review.value = null; confirmation.value = ''; error.value = ''; message.value = ''
  try {
    const result = await api<Review>('/removal/preview','POST',{code:requested})
    if (requested === normalized.value) review.value = result
  } catch(e) { error.value = e instanceof Error ? e.message : '预览失败' }
  finally { busy.value = false }
}
async function execute() {
  if (!canDelete.value || !review.value) return
  if (!window.confirm('将永久删除预览中列出的普通 QB 任务、源文件和整个番号目录，包括所有配套文件、预览片及媒体信息。此操作无法撤销。确认继续？')) return
  const snapshot = review.value
  busy.value = true; error.value = ''; message.value = ''
  try {
    const result = await api<{status:string;tasks:number;links:number;metadata:number}>('/removal/execute','POST',{
      code:snapshot.code,confirm_code:confirmation.value,review_hash:snapshot.review_hash
    })
    message.value = `删除完成 · QB 任务 ${result.tasks} 个 · 硬链接 ${result.links} 个 · 媒体信息 ${result.metadata} 个`
  } catch(e) { error.value = (e instanceof Error ? e.message : '删除请求失败') + '。请重新预览核对现场。' }
  finally { review.value = null; confirmation.value = ''; busy.value = false }
}
function size(n: number) { return Number.isFinite(n) ? `${(n / 1048576).toFixed(2)} MiB` : '—' }
</script>

<template>
  <section class="panel">
    <h2>预览番号资源</h2>
    <p>输入一个番号，查看匹配的普通 QB 任务、源文件和整个番号目录。预览不会修改数据。</p>
    <form @submit.prevent="preview">
      <label class="field"><span>番号</span><input v-model="code" placeholder="例如 ABC-123" :disabled="busy" autocomplete="off" /></label>
      <p v-if="code.trim() && !valid">番号格式无效，请检查输入。</p>
      <button class="primary" :disabled="!valid || busy" type="submit">{{ busy ? '处理中' : '预览匹配资源' }}</button>
    </form>
    <p v-if="error" role="alert">{{ error }}</p>
    <p v-if="message" role="status">{{ message }}</p>
  </section>
  <template v-if="review">
    <section class="panel">
      <h2>{{ review.code }} · 删除审核</h2>
      <p v-if="!review.enabled">当前仅可预览，服务端未启用删除。</p>
      <div v-if="review.blocked.length" role="alert" class="cleanup-review">
        <strong>当前无法删除</strong><ul><li v-for="(reason,i) in review.blocked" :key="i">{{ reason }}</li></ul>
      </div>
      <h3>QB 任务 · {{ review.tasks.length }}</h3>
      <p v-if="!review.tasks.length">未匹配到任务。</p>
      <div v-for="task in review.tasks" :key="task.hash" class="cleanup-review">
        <strong>{{ task.name }}</strong><p class="review-file">{{ task.hash }}</p>
        <ul><li v-for="(file,i) in task.files" :key="i" class="review-file">{{ file.path }} · {{ size(file.size) }}</li></ul>
      </div>
      <h3>硬链接 · {{ review.links.length }}</h3>
      <p v-if="!review.links.length">未匹配到硬链接。</p>
      <ul><li v-for="(file,i) in review.links" :key="i" class="review-file">{{ file.path }} · {{ size(file.size) }}</li></ul>
      <h3>整目录删除 · {{ review.directories?.length || 0 }}</h3>
      <p>以下目录将连同全部内容永久删除，包括视频、预览片、字幕和媒体信息。</p>
      <ul><li v-for="directory in review.directories || []" :key="directory" class="review-file">{{ directory }}</li></ul>
      <h3>目录内其他文件及媒体信息 · {{ review.metadata.length }}</h3>
      <p v-if="!review.metadata.length">未匹配到媒体信息文件。</p>
      <ul><li v-for="(file,i) in review.metadata" :key="i" class="review-file">{{ file.path }} · {{ size(file.size) }}</li></ul>
    </section>
    <section v-if="review.enabled && !review.blocked.length && (review.tasks.length || review.links.length || review.metadata.length || review.directories?.length)" class="panel">
      <h2>确认永久删除</h2>
      <p>QB 任务、源文件及整个番号目录均会永久删除。请输入完整番号后再次确认。</p>
      <form @submit.prevent="execute">
        <label class="field"><span>重新输入 {{ review.code }}</span><input v-model="confirmation" autocomplete="off" :disabled="busy" /></label>
        <button type="submit" class="secondary danger" :disabled="!canDelete">确认永久删除</button>
      </form>
    </section>
  </template>
</template>
