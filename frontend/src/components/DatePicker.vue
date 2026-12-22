<script setup lang="ts">
import { ref, computed, watch, nextTick, onMounted, onUnmounted } from 'vue'
import { ChevronDown, ChevronLeft, ChevronRight, X } from 'lucide-vue-next'
import { useI18n } from '../composables/useI18n'

const { locale } = useI18n()

const props = withDefaults(
  defineProps<{
    modelValue: string
    placeholder?: string
    size?: 'sm' | 'md'
  }>(),
  { size: 'sm' }
)
const emit = defineEmits<{ (e: 'update:modelValue', val: string): void }>()

const isOpen = ref(false)
const pickerRef = ref<HTMLElement | null>(null)
const popoverRef = ref<HTMLElement | null>(null)
const popoverStyle = ref<Record<string, string>>({})

// Current view month/year
const viewYear = ref(new Date().getFullYear())
const viewMonth = ref(new Date().getMonth()) // 0-indexed

const updatePopoverPosition = () => {
  if (!isOpen.value || !pickerRef.value || typeof window === 'undefined') return
  const rect = pickerRef.value.getBoundingClientRect()
  const width = 264
  const estHeight = 296
  const margin = 8
  const spaceBelow = window.innerHeight - rect.bottom - margin
  const spaceAbove = rect.top - margin
  const openUp = spaceBelow < estHeight && spaceAbove > spaceBelow
  const top = openUp
    ? Math.max(margin, rect.top - estHeight - 6)
    : Math.min(window.innerHeight - estHeight - margin, rect.bottom + 6)
  const left = Math.max(
    margin,
    Math.min(rect.right - width, window.innerWidth - width - margin)
  )
  popoverStyle.value = {
    position: 'fixed',
    top: `${Math.round(top)}px`,
    left: `${Math.round(left)}px`,
    width: `${width}px`,
  }
}

const toggle = () => {
  isOpen.value = !isOpen.value
  if (isOpen.value) {
    if (props.modelValue) {
      const d = new Date(props.modelValue + 'T00:00:00')
      if (!Number.isNaN(d.getTime())) {
        viewYear.value = d.getFullYear()
        viewMonth.value = d.getMonth()
      }
    }
    nextTick(updatePopoverPosition)
  }
}

const handleClickOutside = (e: MouseEvent) => {
  const target = e.target as Node
  if (
    pickerRef.value &&
    !pickerRef.value.contains(target) &&
    (!popoverRef.value || !popoverRef.value.contains(target))
  ) {
    isOpen.value = false
  }
}

const handleKeydown = (e: KeyboardEvent) => {
  if (e.key === 'Escape' && isOpen.value) {
    isOpen.value = false
  }
}

watch(isOpen, (open) => {
  if (typeof window === 'undefined') return
  if (open) {
    window.addEventListener('resize', updatePopoverPosition)
    window.addEventListener('scroll', updatePopoverPosition, true)
    window.addEventListener('keydown', handleKeydown)
  } else {
    window.removeEventListener('resize', updatePopoverPosition)
    window.removeEventListener('scroll', updatePopoverPosition, true)
    window.removeEventListener('keydown', handleKeydown)
  }
})

onMounted(() => document.addEventListener('mousedown', handleClickOutside))
onUnmounted(() => {
  document.removeEventListener('mousedown', handleClickOutside)
  if (typeof window !== 'undefined') {
    window.removeEventListener('resize', updatePopoverPosition)
    window.removeEventListener('scroll', updatePopoverPosition, true)
    window.removeEventListener('keydown', handleKeydown)
  }
})

const weekDays = computed(() => {
  if (locale.value === 'zh') return ['日', '一', '二', '三', '四', '五', '六']
  return ['Su', 'Mo', 'Tu', 'We', 'Th', 'Fr', 'Sa']
})

const monthLabel = computed(() => {
  const d = new Date(viewYear.value, viewMonth.value, 1)
  if (locale.value === 'zh') {
    return `${viewYear.value}年${viewMonth.value + 1}月`
  }
  return d.toLocaleDateString('en-US', { year: 'numeric', month: 'short' })
})

const days = computed(() => {
  const firstDay = new Date(viewYear.value, viewMonth.value, 1).getDay()
  const daysInMonth = new Date(viewYear.value, viewMonth.value + 1, 0).getDate()
  const result: { day: number; date: string; isToday: boolean; isSelected: boolean }[] = []
  
  // Empty slots before first day
  for (let i = 0; i < firstDay; i++) {
    result.push({ day: 0, date: '', isToday: false, isSelected: false })
  }
  
  const today = new Date()
  const todayStr = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, '0')}-${String(today.getDate()).padStart(2, '0')}`
  
  for (let d = 1; d <= daysInMonth; d++) {
    const dateStr = `${viewYear.value}-${String(viewMonth.value + 1).padStart(2, '0')}-${String(d).padStart(2, '0')}`
    result.push({
      day: d,
      date: dateStr,
      isToday: dateStr === todayStr,
      isSelected: dateStr === props.modelValue
    })
  }
  return result
})

const prevMonth = () => {
  if (viewMonth.value === 0) {
    viewMonth.value = 11
    viewYear.value--
  } else {
    viewMonth.value--
  }
}

const nextMonth = () => {
  if (viewMonth.value === 11) {
    viewMonth.value = 0
    viewYear.value++
  } else {
    viewMonth.value++
  }
}

const selectDate = (dateStr: string) => {
  if (!dateStr) return
  emit('update:modelValue', dateStr)
  isOpen.value = false
}

const clear = (e: Event) => {
  e.stopPropagation()
  emit('update:modelValue', '')
}

const displayValue = computed(() => {
  if (!props.modelValue) return ''
  const d = new Date(props.modelValue + 'T00:00:00')
  if (locale.value === 'zh') {
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
  }
  return d.toLocaleDateString('en-US', { year: 'numeric', month: 'short', day: 'numeric' })
})
</script>

<template>
  <div class="relative w-full" ref="pickerRef">
    <div class="relative flex items-center">
      <button
        type="button"
        @click="toggle"
        class="w-full flex items-center justify-between rounded-md tg-input"
        :class="[
          size === 'sm' ? 'h-9 pl-2.5 text-xs' : 'h-9 sm:h-10 pl-3 text-sm',
          modelValue ? 'pr-12' : 'pr-2.5',
        ]"
      >
        <span class="truncate" :class="!modelValue ? 'text-[var(--tg-muted)]' : ''">{{ displayValue || placeholder || (locale === 'zh' ? '选择日期' : 'Select date') }}</span>
        <ChevronDown class="w-4 h-4 text-[var(--tg-muted)] transition-transform shrink-0" :class="isOpen ? 'rotate-180 text-emerald-400' : ''" />
      </button>
      <button
        v-if="modelValue"
        type="button"
        @click="clear"
        :aria-label="locale === 'zh' ? '清除日期' : 'Clear date'"
        class="absolute right-7 p-1 rounded text-[var(--tg-muted)] hover:text-[var(--tg-text)]"
      >
        <X class="w-3 h-3" />
      </button>
    </div>

    <Teleport to="body">
      <div
        v-if="isOpen"
        ref="popoverRef"
        :style="popoverStyle"
        class="z-[90] rounded-md tg-glass p-3"
      >
        <!-- Month navigation -->
        <div class="flex items-center justify-between mb-2">
          <button type="button" @click="prevMonth" :aria-label="locale === 'zh' ? '上个月' : 'Previous month'" :title="locale === 'zh' ? '上个月' : 'Previous month'" class="p-1 text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-subtle)] rounded-md transition-colors">
            <ChevronLeft class="w-4 h-4" />
          </button>
          <span class="text-xs font-semibold text-[var(--tg-text)]">{{ monthLabel }}</span>
          <button type="button" @click="nextMonth" :aria-label="locale === 'zh' ? '下个月' : 'Next month'" :title="locale === 'zh' ? '下个月' : 'Next month'" class="p-1 text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-subtle)] rounded-md transition-colors">
            <ChevronRight class="w-4 h-4" />
          </button>
        </div>

        <!-- Week days header -->
        <div class="grid grid-cols-7 gap-0 mb-1">
          <div v-for="wd in weekDays" :key="wd" class="text-center text-[10px] text-[var(--tg-muted)] font-medium py-1">{{ wd }}</div>
        </div>

        <!-- Days grid -->
        <div class="grid grid-cols-7 gap-0.5">
          <button
            v-for="(item, idx) in days"
            :key="idx"
            type="button"
            @click="selectDate(item.date)"
            :disabled="!item.day"
            class="h-8 w-8 mx-auto flex items-center justify-center text-xs rounded-md transition-colors"
            :class="[
              !item.day ? 'invisible' : '',
              item.isSelected ? 'bg-emerald-600 text-white font-semibold' : '',
              item.isToday && !item.isSelected ? 'border border-emerald-500/60 text-emerald-400 font-medium' : '',
              !item.isSelected && !item.isToday && item.day ? 'text-[var(--tg-text)] hover:bg-[var(--tg-subtle)]' : ''
            ]"
          >
            {{ item.day || '' }}
          </button>
        </div>
      </div>
    </Teleport>
  </div>
</template>
