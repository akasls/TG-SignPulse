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
  sm: 'w-6.5 h-6.5 rounded-[6px]',
  md: 'w-8.5 h-8.5 rounded-[7px]',
  lg: 'w-10 h-10 rounded-[8px]',
}
</script>

<template>
  <div
    :class="[
      sizeClasses[size],
      'bg-[#111827] dark:bg-[#171c26] border border-black/10 dark:border-white/12 text-white flex items-center justify-center shrink-0 select-none',
    ]"
    aria-label="TG-SignPulse Logo"
  >
    <svg viewBox="0 0 64 64" fill="none" class="w-[78%] h-[78%]" xmlns="http://www.w3.org/2000/svg">
      <path
        d="M10 34H19L26 18L34 46L40 29H44.5"
        stroke="currentColor"
        stroke-width="5.2"
        stroke-linecap="round"
        stroke-linejoin="round"
      />
      <circle cx="52.5" cy="29" r="4.5" fill="#10B981" />
    </svg>
  </div>
</template>
