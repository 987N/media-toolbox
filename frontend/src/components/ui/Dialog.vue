<script setup lang="ts">
import { DialogRoot, DialogPortal, DialogOverlay, DialogContent, DialogTitle } from 'reka-ui'
import { X } from 'lucide-vue-next'
defineProps<{title:string; drawer?:boolean}>()
const emit = defineEmits<{close: []}>()
</script>

<template>
  <DialogRoot :open="true" @update:open="value => !value && emit('close')">
    <DialogPortal>
      <DialogOverlay class="overlay" :class="{'drawer-overlay':drawer}">
        <DialogContent :class="drawer ? 'drawer' : 'dialog'" :aria-describedby="undefined">
          <div class="dialog-heading">
            <DialogTitle>{{ title }}</DialogTitle>
            <button class="icon" aria-label="关闭" @click="emit('close')"><X :size="19" /></button>
          </div>
          <slot />
        </DialogContent>
      </DialogOverlay>
    </DialogPortal>
  </DialogRoot>
</template>
