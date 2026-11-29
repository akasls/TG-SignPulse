<script setup lang="ts">
import GlobalToast from './components/GlobalToast.vue'
import GlobalConfirm from './components/GlobalConfirm.vue'
</script>

<template>
  <router-view />
  <GlobalToast />
  <GlobalConfirm />
</template>
