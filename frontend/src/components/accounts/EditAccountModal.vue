<script setup lang="ts">
import { getAuthToken } from '../../lib/jwt'
import { ref, watch } from 'vue'
import Modal from '../Modal.vue'
import { updateAccount, testProxyConnectivity } from '../../lib/api'
import { useI18n } from '../../composables/useI18n'
import { useToast } from '../../composables/useToast'

const { t, locale } = useI18n()
const toast = useToast()

const props = defineProps<{ 
  isOpen: boolean
  account: any
}>()

const emit = defineEmits<{ (e: 'close'): void, (e: 'success'): void, (e: 'relogin', name: string): void }>()

const form = ref({
  new_account_name: '',
  remark: '',
  proxy: '',
})
const loading = ref(false)
const testingProxy = ref(false)
const error = ref('')

const handleTestProxy = async () => {
  const token = getAuthToken()
  if (!token) return
  if (!form.value.proxy.trim()) {
    toast.info(locale.value === 'zh' ? '请先输入账号代理地址' : 'Enter proxy URL first')
    return
  }
  testingProxy.value = true
  try {
    const res = await testProxyConnectivity(token, form.value.proxy.trim())
    if (res.ok) toast.success(res.message)
    else toast.error(res.message)
  } catch (e: any) {
    toast.error(e.message || (locale.value === 'zh' ? '代理测试失败' : 'Proxy test failed'))
  } finally {
    testingProxy.value = false
  }
}

watch(() => props.isOpen, (val) => {
  if (val && props.account) {
    form.value = {
      new_account_name: props.account.name || '',
      remark: props.account.remark || '',
      proxy: props.account.proxy || '',
    }
    error.value = ''
  }
})

const handleSave = async () => {
  const token = getAuthToken()
  if (!token || !props.account) return

  loading.value = true
  error.value = ''
  try {
    await updateAccount(token, props.account.name, {
      new_account_name: form.value.new_account_name || null,
      remark: form.value.remark || null,
      proxy: form.value.proxy || null,
    })
    emit('success')
    emit('close')
  } catch (e: any) {
    error.value = e.message || t('editAccount.saveFailed')
  } finally {
    loading.value = false
  }
}
</script>

<template>
  <Modal :isOpen="isOpen" @close="$emit('close')" :title="t('editAccount.title')">
    <div class="space-y-4">
      <div v-if="error" class="text-xs text-rose-400 bg-rose-500/10 p-2.5 rounded-md border border-rose-500/25">
        {{ error }}
      </div>

      <div class="space-y-1.5">
        <label class="text-xs text-[var(--tg-muted)] block">{{ t('editAccount.nameLabel') }}</label>
        <input 
          v-model="form.new_account_name"
          type="text" 
          :placeholder="t('editAccount.namePlaceholder')"
          class="tg-input w-full h-9 rounded-md px-3 text-xs"
        >
      </div>

      <div class="space-y-1.5">
        <label class="text-xs text-[var(--tg-muted)] block">{{ t('editAccount.remarkLabel') }}</label>
        <input 
          v-model="form.remark"
          type="text" 
          :placeholder="t('editAccount.remarkPlaceholder')"
          class="tg-input w-full h-9 rounded-md px-3 text-xs"
        >
      </div>

      <div class="space-y-1.5">
        <div class="flex items-center justify-between gap-2">
          <label class="text-xs text-[var(--tg-muted)] block">{{ t('editAccount.proxyLabel') }}</label>
          <button
            type="button"
            @click="handleTestProxy"
            :disabled="testingProxy || !form.proxy.trim()"
            class="tg-btn-soft h-6 px-2 rounded text-[11px] disabled:opacity-40"
          >
            {{ testingProxy ? (locale === 'zh' ? '测试中...' : 'Testing...') : (locale === 'zh' ? '测试连通性' : 'Test Proxy') }}
          </button>
        </div>
        <input 
          v-model="form.proxy"
          type="text" 
          placeholder="socks5://..."
          class="tg-input w-full h-9 rounded-md px-3 text-xs font-mono"
        >
      </div>
    </div>

    <template #footer>
      <div class="flex-1">
        <button 
          @click="$emit('relogin', account?.name)"
          class="h-8 px-3 rounded-md text-xs text-rose-400 hover:bg-rose-500/10 transition-colors border border-rose-500/30"
        >
          {{ t('editAccount.relogin') }}
        </button>
      </div>
      <button 
        @click="$emit('close')"
        class="h-8 px-3.5 rounded-md text-xs text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-subtle)] transition-colors"
      >
        {{ t('editAccount.cancel') }}
      </button>
      <button 
        @click="handleSave"
        :disabled="loading"
        class="h-8 px-4 rounded-md text-xs font-medium tg-accent-btn disabled:opacity-50"
      >
        {{ loading ? t('editAccount.saving') : t('editAccount.saveChanges') }}
      </button>
    </template>
  </Modal>
</template>
