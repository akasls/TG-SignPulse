<script setup lang="ts">
import { ref, onMounted, onUnmounted, computed } from 'vue'
import { ChevronDown, Check, X } from 'lucide-vue-next'
import { useI18n } from '../composables/useI18n'

const { t, locale } = useI18n()

const props = defineProps<{
  modelValue: string[]
  options: { label: string; value: string }[]
  placeholder?: string
  disabled?: boolean
  className?: string
  allMode?: boolean
}>()

const emit = defineEmits<{
  (e: 'update:modelValue', val: string[]): void
  (e: 'update:allMode', val: boolean): void
}>()

const isOpen = ref(false)
const selectRef = ref<HTMLElement | null>(null)

const toggle = () => {
  if (props.disabled) return
  isOpen.value = !isOpen.value
}

const toggleAllMode = () => {
  if (props.allMode) {
    emit('update:allMode', false)
    emit('update:modelValue', [])
  } else {
    emit('update:allMode', true)
    emit('update:modelValue', props.options.map((o) => o.value))
    isOpen.value = false
  }
}

const select = (val: string) => {
  // Clicking any individual account while in allMode immediately switches to multi-select with that account checked
  if (props.allMode) {
    emit('update:allMode', false)
    emit('update:modelValue', [val])
    return
  }
  const next = [...props.modelValue]
  const idx = next.indexOf(val)
  if (idx > -1) next.splice(idx, 1)
  else next.push(val)
  emit('update:modelValue', next)
}

const removeSelected = (val: string) => {
  if (props.allMode) return
  const next = props.modelValue.filter((v) => v !== val)
  emit('update:modelValue', next)
}

const handleClickOutside = (e: MouseEvent) => {
  if (selectRef.value && !selectRef.value.contains(e.target as Node)) {
    isOpen.value = false
  }
}

const handleKeydown = (e: KeyboardEvent) => {
  if (e.key === 'Escape' && isOpen.value) {
    isOpen.value = false
  }
}

onMounted(() => {
  document.addEventListener('click', handleClickOutside)
  document.addEventListener('keydown', handleKeydown)
})
onUnmounted(() => {
  document.removeEventListener('click', handleClickOutside)
  document.removeEventListener('keydown', handleKeydown)
})

const selectedLabel = computed(() => {
  if (props.allMode) return t('multiSelect.allAccounts')
  if (props.modelValue.length === 0) return props.placeholder || t('multiSelect.placeholder')
  if (props.modelValue.length === 1) {
    return props.options.find((o) => o.value === props.modelValue[0])?.label || props.modelValue[0]
  }
  return locale.value === 'zh'
    ? `已选 ${props.modelValue.length} 个账号`
    : `${props.modelValue.length} ${t('multiSelect.selected')}`
})

const selectedItems = computed(() => {
  if (props.allMode) return []
  return props.modelValue.map((v) => ({
    value: v,
    label: props.options.find((o) => o.value === v)?.label || v,
  }))
})
</script>

<template>
  <div class="relative space-y-1.5" ref="selectRef" :class="className || 'w-full'">
    <button
      type="button"
      @click="toggle"
      :disabled="disabled"
      role="combobox"
      :aria-expanded="isOpen"
      class="w-full flex items-center justify-between h-8.5 px-2.5 rounded text-xs tg-input disabled:opacity-50 disabled:cursor-not-allowed"
    >
      <span class="truncate" :class="allMode ? 'text-emerald-400 font-medium' : ''">
        {{ selectedLabel }}
      </span>
      <ChevronDown
        class="w-4 h-4 text-[var(--tg-muted)] transition-transform shrink-0"
        :class="isOpen ? 'rotate-180' : ''"
      />
    </button>

    <!-- Selected Account Chips for Multi-Select Clarity -->
    <div v-if="selectedItems.length > 0" class="flex flex-wrap gap-1">
      <span
        v-for="item in selectedItems"
        :key="item.value"
        class="inline-flex items-center gap-1 px-2 py-0.5 rounded text-[11px] font-mono bg-emerald-500/12 text-emerald-300 border border-emerald-500/25"
      >
        <span class="truncate max-w-[120px]">{{ item.label }}</span>
        <button
          type="button"
          @click.stop="removeSelected(item.value)"
          class="hover:text-[var(--tg-text)] transition-colors"
          :aria-label="locale === 'zh' ? `移除 ${item.label}` : `Remove ${item.label}`"
        >
          <X class="w-2.5 h-2.5" />
        </button>
      </span>
    </div>

    <div
      v-if="isOpen"
      role="listbox"
      class="absolute z-[60] w-full mt-1 rounded tg-glass py-1 max-h-60 overflow-y-auto"
    >
      <!-- All Accounts toggle -->
      <button
        type="button"
        @click.stop="toggleAllMode"
        class="w-full text-left px-3 py-2 text-xs hover:bg-[var(--tg-hover)] flex items-center justify-between border-b border-[var(--tg-border)] mb-1"
        :class="allMode ? 'text-emerald-300 bg-emerald-500/15' : 'text-[var(--tg-text)]'"
      >
        <span class="truncate font-medium">{{ t('multiSelect.allAccounts') }}</span>
        <span
          class="w-4 h-4 rounded flex items-center justify-center border shrink-0 transition-colors"
          :class="allMode ? 'bg-emerald-600 border-emerald-500 text-white' : 'border-[var(--tg-border)]'"
        >
          <Check v-if="allMode" class="w-3 h-3" />
        </span>
      </button>

      <!-- Individual accounts (always clickable for direct multi-select!) -->
      <button
        v-for="opt in options"
        :key="opt.value"
        type="button"
        @click.stop="select(opt.value)"
        class="w-full text-left px-3 py-2 text-xs hover:bg-[var(--tg-hover)] flex items-center justify-between gap-2 transition-colors"
        :class="
          !allMode && modelValue.includes(opt.value)
            ? 'text-emerald-300 bg-emerald-500/12'
            : 'text-[var(--tg-text)]'
        "
      >
        <span class="truncate font-mono">{{ opt.label }}</span>
        <span
          class="w-4 h-4 rounded flex items-center justify-center border shrink-0 transition-colors"
          :class="
            !allMode && modelValue.includes(opt.value)
              ? 'bg-emerald-600 border-emerald-500 text-white'
              : 'border-[var(--tg-border)]'
          "
        >
          <Check v-if="!allMode && modelValue.includes(opt.value)" class="w-3 h-3" />
        </span>
      </button>
      <div v-if="!options.length" class="px-3 py-2 text-xs text-[var(--tg-muted)]">
        {{ t('multiSelect.noOptions') }}
      </div>
    </div>
  </div>
</template>
