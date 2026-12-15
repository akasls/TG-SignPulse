<script setup lang="ts">
withDefaults(
  defineProps<{
    size?: 'sm' | 'md' | 'lg'
  }>(),
  {
    size: 'sm',
  }
)

const sizeClasses: Record<'sm' | 'md' | 'lg', string> = {
  sm: 'w-7 h-7 rounded-md',
  md: 'w-9 h-9 rounded-lg',
  lg: 'w-11 h-11 rounded-lg',
}
</script>

<template>
  <div
    :class="[
      sizeClasses[size],
      'bg-zinc-900 border border-white/15 text-zinc-100 flex items-center justify-center shrink-0 select-none',
    ]"
    aria-label="TG-SignPulse Logo"
  >
    <svg viewBox="0 0 64 64" fill="none" class="w-4/5 h-4/5" xmlns="http://www.w3.org/2000/svg">
      <path
        d="M11 34H19.5L26.5 18L34 46L40 29H44.5"
        stroke="currentColor"
        stroke-width="5"
        stroke-linecap="round"
        stroke-linejoin="round"
      />
      <circle cx="52" cy="29" r="4.5" fill="#3b82f6" />
    </svg>
  </div>
</template>
