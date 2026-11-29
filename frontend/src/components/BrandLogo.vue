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
  sm: 'w-7 h-7',
  md: 'w-10 h-10',
  lg: 'w-12 h-12',
}
</script>

<template>
  <div
    :class="[
      sizeClasses[size],
      'bg-gray-900 dark:bg-gray-100 text-white dark:text-gray-950 flex items-center justify-center shrink-0 select-none',
    ]"
    aria-label="TG-SignPulse Logo"
  >
    <svg viewBox="0 0 64 64" fill="none" class="w-full h-full" xmlns="http://www.w3.org/2000/svg">
      <path
        d="M11 34H19.5L26.5 18L34 46L40 29H44.5"
        stroke="currentColor"
        stroke-width="5"
        stroke-linecap="round"
        stroke-linejoin="round"
      />
      <circle cx="52" cy="29" r="4" fill="#10B981" />
    </svg>
  </div>
</template>
