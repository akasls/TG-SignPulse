<script setup lang="ts">
import { ref, computed, watch, nextTick, onMounted, onBeforeUnmount, onUnmounted } from 'vue'
import { ChevronDown, Check } from 'lucide-vue-next'

export interface SelectOption {
  label: string
  value: string | number
  disabled?: boolean
  indent?: boolean
}

const props = withDefaults(
  defineProps<{
    modelValue: string | number | undefined | null
    options: SelectOption[]
    placeholder?: string
    disabled?: boolean
    className?: string
    triggerClass?: string
    panelClass?: string
    size?: 'xs' | 'sm' | 'md'
    emptyText?: string
  }>(),
  {
    placeholder: '请选择',
    disabled: false,
    className: '',
    triggerClass: '',
    panelClass: '',
    size: 'md',
    emptyText: '无选项',
  }
)

const emit = defineEmits<{
  (e: 'update:modelValue', val: string | number): void
  (e: 'change', val: string | number): void
}>()

const isOpen = ref(false)
const triggerRef = ref<HTMLElement | null>(null)
const panelRef = ref<HTMLElement | null>(null)
const activeIndex = ref(-1)
const openUpward = ref(false)
const panelStyle = ref<Record<string, string>>({})

const normalizedValue = computed(() => (props.modelValue ?? ''))

const selectedLabel = computed(() => {
  const opt = props.options.find((o) => o.value === normalizedValue.value)
  return opt ? opt.label : props.placeholder || '请选择'
})

const hasSelection = computed(() =>
  props.options.some((o) => o.value === normalizedValue.value)
)

const sizeClasses = computed(() => {
  if (props.size === 'xs') return 'h-8 px-2.5 text-xs rounded-xl gap-1.5'
  if (props.size === 'sm') return 'h-9 px-2.5 text-xs rounded-xl gap-2'
  return 'h-9 sm:h-10 px-3 text-sm rounded-xl gap-2'
})

const optionSizeClasses = computed(() => {
  if (props.size === 'xs' || props.size === 'sm') return 'py-1.5 text-xs'
  return 'py-2 text-sm'
})

const updatePosition = () => {
  if (!triggerRef.value) return
  const rect = triggerRef.value.getBoundingClientRect()
  const vw = window.innerWidth
  const vh = window.innerHeight
  // Close cleanly if the anchor trigger itself scrolled outside the viewport
  if (rect.bottom < 0 || rect.top > vh || rect.width === 0) {
    closeMenu()
    return
  }

  const estimatedHeight = Math.min(props.options.length * 36 + 12, 248)
  const spaceBelow = Math.max(0, vh - rect.bottom - 12)
  const spaceAbove = Math.max(0, rect.top - 12)
  const flipUp = spaceBelow < estimatedHeight && spaceAbove > spaceBelow
  openUpward.value = flipUp

  const width = Math.max(rect.width, 140)
  const maxLeft = Math.max(8, vw - width - 8)
  const left = Math.min(Math.max(8, rect.left), maxLeft)

  if (flipUp) {
    const maxH = Math.min(248, Math.max(96, spaceAbove))
    const clampedBottom = Math.min(Math.max(8, vh - rect.top + 6), Math.max(8, vh - maxH - 8))
    panelStyle.value = {
      position: 'fixed',
      left: `${left}px`,
      bottom: `${clampedBottom}px`,
      width: `${Math.min(width, vw - 16)}px`,
      maxHeight: `${maxH}px`,
    }
  } else {
    const maxH = Math.min(248, Math.max(96, spaceBelow))
    const clampedTop = Math.min(Math.max(8, rect.bottom + 6), Math.max(8, vh - maxH - 8))
    panelStyle.value = {
      position: 'fixed',
      left: `${left}px`,
      top: `${clampedTop}px`,
      width: `${Math.min(width, vw - 16)}px`,
      maxHeight: `${maxH}px`,
    }
  }
}

const openMenu = async () => {
  if (props.disabled) return
  isOpen.value = true
  const curIdx = props.options.findIndex((o) => !o.disabled && o.value === normalizedValue.value)
  activeIndex.value = curIdx >= 0 ? curIdx : props.options.findIndex((o) => !o.disabled)
  await nextTick()
  updatePosition()
  // Scroll selected option into view
  if (panelRef.value && activeIndex.value >= 0) {
    const activeEl = panelRef.value.querySelector(`[data-opt-idx="${activeIndex.value}"]`) as HTMLElement | null
    activeEl?.scrollIntoView({ block: 'nearest' })
  }
}

const closeMenu = () => {
  isOpen.value = false
}

const toggle = () => {
  if (props.disabled) return
  if (isOpen.value) {
    closeMenu()
  } else {
    openMenu()
  }
}

const select = (val: string | number) => {
  emit('update:modelValue', val)
  emit('change', val)
  closeMenu()
}

const moveActive = (delta: number) => {
  const len = props.options.length
  if (!len) return
  let idx = activeIndex.value
  for (let tries = 0; tries < len; tries++) {
    idx = (idx + delta + len) % len
    if (!props.options[idx].disabled) {
      activeIndex.value = idx
      const activeEl = panelRef.value?.querySelector(`[data-opt-idx="${idx}"]`) as HTMLElement | null
      activeEl?.scrollIntoView({ block: 'nearest' })
      return
    }
  }
}

const handleKeydown = (e: KeyboardEvent) => {
  if (props.disabled) return
  if (e.key === 'Escape' && isOpen.value) {
    e.preventDefault()
    e.stopPropagation()
    closeMenu()
    return
  }
  if (e.key === 'ArrowDown') {
    e.preventDefault()
    if (!isOpen.value) {
      openMenu()
    } else {
      moveActive(1)
    }
    return
  }
  if (e.key === 'ArrowUp') {
    e.preventDefault()
    if (!isOpen.value) {
      openMenu()
    } else {
      moveActive(-1)
    }
    return
  }
  if ((e.key === 'Enter' || e.key === ' ') && isOpen.value) {
    e.preventDefault()
    const opt = props.options[activeIndex.value]
    if (opt && !opt.disabled) {
      select(opt.value)
    }
  }
}

const handlePointerDownOutside = (e: MouseEvent) => {
  if (!isOpen.value) return
  const target = e.target
  if (!(target instanceof Node)) {
    closeMenu()
    return
  }
  if (triggerRef.value?.contains(target) || panelRef.value?.contains(target)) {
    return
  }
  closeMenu()
}

const handleViewportChange = (e?: Event) => {
  if (!isOpen.value) return
  // Ignore scroll events originating inside the dropdown panel itself
  if (e && e.target instanceof Node && panelRef.value && panelRef.value.contains(e.target)) {
    return
  }
  updatePosition()
}

watch(isOpen, (open) => {
  if (open) {
    window.addEventListener('resize', handleViewportChange)
    window.addEventListener('scroll', handleViewportChange, true)
  } else {
    window.removeEventListener('resize', handleViewportChange)
    window.removeEventListener('scroll', handleViewportChange, true)
  }
})

onMounted(() => {
  document.addEventListener('mousedown', handlePointerDownOutside)
})

onBeforeUnmount(() => {
  isOpen.value = false
  document.removeEventListener('mousedown', handlePointerDownOutside)
  window.removeEventListener('resize', handleViewportChange)
  window.removeEventListener('scroll', handleViewportChange, true)
})

onUnmounted(() => {
  document.removeEventListener('mousedown', handlePointerDownOutside)
  window.removeEventListener('resize', handleViewportChange)
  window.removeEventListener('scroll', handleViewportChange, true)
})
</script>

<template>
  <div class="relative inline-block" :class="className || 'w-full'">
    <button
      ref="triggerRef"
      type="button"
      role="combobox"
      :aria-expanded="isOpen"
      :disabled="disabled"
      @click="toggle"
      @keydown="handleKeydown"
      class="w-full flex items-center justify-between border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] outline-none transition-all duration-150 focus:border-violet-500 dark:focus:border-violet-400 hover:border-[var(--tg-border-strong,var(--tg-border))] disabled:opacity-50 disabled:cursor-not-allowed text-left"
      :class="[
        sizeClasses,
        isOpen ? 'border-violet-600 dark:border-violet-400 ring-2 ring-violet-600/15' : '',
        triggerClass,
      ]"
    >
      <span class="truncate" :class="!hasSelection ? 'text-[var(--tg-muted)]' : ''">
        {{ selectedLabel }}
      </span>
      <ChevronDown
        class="flex-shrink-0 text-[var(--tg-muted)] transition-transform duration-150"
        :class="[size === 'xs' ? 'w-3.5 h-3.5' : 'w-4 h-4', isOpen ? 'rotate-180 text-violet-600 dark:text-violet-400' : '']"
      />
    </button>

    <Teleport to="body">
      <Transition
        enter-active-class="transition duration-120 ease-out"
        enter-from-class="opacity-0 scale-[0.98]"
        enter-to-class="opacity-100 scale-100"
        leave-active-class="transition duration-90 ease-in"
        leave-from-class="opacity-100 scale-100"
        leave-to-class="opacity-0 scale-[0.98]"
      >
        <div
          v-if="isOpen"
          ref="panelRef"
          role="listbox"
          :style="panelStyle"
          class="z-[220] rounded-xl bg-[var(--tg-surface)] border border-[var(--tg-border)] shadow-xl shadow-black/10 dark:shadow-black/40 py-1 overflow-y-auto overscroll-contain backdrop-blur-md"
          :class="[openUpward ? 'origin-bottom' : 'origin-top', panelClass]"
        >
          <button
            v-for="(opt, idx) in options"
            :key="`${String(opt.value)}_${idx}`"
            :data-opt-idx="idx"
            type="button"
            role="option"
            :aria-selected="normalizedValue === opt.value"
            @mouseenter="!opt.disabled && (activeIndex = idx)"
            @click="!opt.disabled && select(opt.value)"
            class="w-full text-left flex items-center justify-between gap-2 transition-colors"
            :class="[
              optionSizeClasses,
              opt.disabled
                ? 'text-[11px] font-semibold text-[var(--tg-muted)] uppercase tracking-wider cursor-default pt-2.5 pb-1 px-3'
                : 'cursor-pointer',
              !opt.disabled && normalizedValue === opt.value
                ? 'text-violet-700 dark:text-violet-300 bg-violet-500/10 dark:bg-violet-500/15 font-medium'
                : !opt.disabled && activeIndex === idx
                  ? 'bg-[var(--tg-subtle)] text-[var(--tg-text)]'
                  : !opt.disabled
                    ? 'text-[var(--tg-text)] hover:bg-[var(--tg-subtle)]'
                    : '',
              opt.indent ? 'pl-6 pr-3' : 'px-3',
            ]"
          >
            <span class="truncate">{{ opt.label }}</span>
            <Check
              v-if="normalizedValue === opt.value && !opt.disabled"
              class="w-3.5 h-3.5 text-violet-600 dark:text-violet-400 flex-shrink-0"
            />
          </button>
          <div v-if="!options.length" class="px-3 py-2 text-xs text-[var(--tg-muted)] text-center">
            {{ emptyText }}
          </div>
        </div>
      </Transition>
    </Teleport>
  </div>
</template>
