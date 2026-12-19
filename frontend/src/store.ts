import { defineStore } from 'pinia'
import { ref } from 'vue'
import { api, type Task, type MediaFile } from './api'
import { demoEnabled } from './demo'

export const useDownloads = defineStore('downloads', () => {
  const tasks = ref<Task[]>([])
  const files = ref<MediaFile[]>([])
  const error = ref('')
  const connected = ref(false)
  const loading = ref(false)
  let events: EventSource | undefined
  async function refresh() {
    loading.value = true
    try {
      const [t, f] = await Promise.all([api('/tasks'), api('/files')])
      tasks.value = t.tasks ?? []
      files.value = f.files ?? []
      error.value = ''
    } catch (e) { error.value = String(e instanceof Error ? e.message : e) }
    finally { loading.value = false }
  }
  function start() {
    void refresh()
    if (demoEnabled) { connected.value = true; return }
    events = new EventSource('/api/events')
    events.onopen = () => { connected.value = true }
    events.onmessage = () => { void refresh() }
    events.onerror = () => { connected.value = false }
  }
  function stop() { events?.close() }
  return { tasks, files, error, connected, loading, refresh, start, stop }
})
