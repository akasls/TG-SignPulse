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
  sm: 'w-8 h-8 rounded-xl',
  md: 'w-10 h-10 rounded-xl',
  lg: 'w-12 h-12 rounded-2xl',
}
</script>

<template>
  <div
    :class="[
      sizeClasses[size],
      'bg-gradient-to-br from-violet-600 to-indigo-600 text-white flex items-center justify-center shrink-0 select-none shadow-lg shadow-violet-600/30',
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
      <circle cx="52" cy="29" r="4.5" fill="#22d3ee" />
    </svg>
  </div>
</template>
