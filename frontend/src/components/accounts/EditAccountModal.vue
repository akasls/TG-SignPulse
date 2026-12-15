<script setup lang="ts">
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
  tags: [] as string[],
})
const tagInput = ref('')
const quickTagPresets = ['主力', 'Emby', '监控', '小号']

const addTag = (raw?: string) => {
  const clean = (raw ?? tagInput.value).trim().replace(/^[#@]+/, '').slice(0, 24)
  if (!clean) return
  if (!form.value.tags.some((t) => t.toLowerCase() === clean.toLowerCase())) {
    form.value.tags.push(clean)
  }
  if (raw === undefined) tagInput.value = ''
}

const removeTag = (idx: number) => {
  form.value.tags.splice(idx, 1)
}
const loading = ref(false)
const testingProxy = ref(false)
const error = ref('')

const handleTestProxy = async () => {
  const token = localStorage.getItem('tg-signer-token') || ''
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
      tags: Array.isArray(props.account.tags) ? [...props.account.tags] : [],
    }
    tagInput.value = ''
    error.value = ''
  }
})

const handleSave = async () => {
  const token = localStorage.getItem('tg-signer-token')
  if (!token || !props.account) return

  if (tagInput.value.trim()) {
    addTag()
  }

  loading.value = true
  error.value = ''
  try {
    await updateAccount(token, props.account.name, {
      new_account_name: form.value.new_account_name || null,
      remark: form.value.remark || null,
      proxy: form.value.proxy || null,
      tags: form.value.tags,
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
      <div v-if="error" class="text-xs text-rose-600 dark:text-rose-400 bg-rose-500/10 p-2.5 rounded-xl border border-rose-500/25">
        {{ error }}
      </div>

      <div class="space-y-1.5">
        <label class="text-xs text-[var(--tg-muted)] block">{{ t('editAccount.nameLabel') }}</label>
        <input 
          v-model="form.new_account_name"
          type="text" 
          :placeholder="t('editAccount.namePlaceholder')"
          class="w-full rounded-xl bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] px-3 py-2 text-sm outline-none transition-colors focus:border-violet-500"
        >
      </div>

      <div class="space-y-1.5">
        <label class="text-xs text-[var(--tg-muted)] block">{{ t('editAccount.remarkLabel') }}</label>
        <input 
          v-model="form.remark"
          type="text" 
          :placeholder="t('editAccount.remarkPlaceholder')"
          class="w-full rounded-xl bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] px-3 py-2 text-sm outline-none transition-colors focus:border-violet-500"
        >
      </div>

      <div class="space-y-1.5">
        <div class="flex items-center justify-between gap-2">
          <label class="text-xs text-[var(--tg-muted)] block">{{ t('editAccount.proxyLabel') }}</label>
          <button
            type="button"
            @click="handleTestProxy"
            :disabled="testingProxy || !form.proxy.trim()"
            class="px-2.5 py-0.5 rounded-lg text-[11px] border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-violet-600 dark:text-violet-400 hover:border-violet-600 disabled:opacity-40"
          >
            {{ testingProxy ? (locale === 'zh' ? '测试中...' : 'Testing...') : (locale === 'zh' ? '测试连通性' : 'Test Proxy') }}
          </button>
        </div>
        <input 
          v-model="form.proxy"
          type="text" 
          placeholder="socks5://..."
          class="w-full rounded-xl bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] px-3 py-2 text-sm font-mono outline-none transition-colors focus:border-violet-500"
        >
      </div>

      <!-- Account Group Tags -->
      <div class="space-y-2">
        <label class="text-xs text-[var(--tg-muted)] block">
          {{ locale === 'zh' ? '分组标签（可在任务中按 @tag:标签 批量绑定账号）' : 'Account Tags (use @tag:name in workflows)' }}
        </label>
        <div v-if="form.tags.length > 0" class="flex flex-wrap gap-1.5">
          <span
            v-for="(tag, idx) in form.tags"
            :key="tag"
            class="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-xs bg-violet-50 dark:bg-violet-600 text-violet-700 dark:text-violet-100"
          >
            <span>#{{ tag }}</span>
            <button type="button" @click="removeTag(idx)" class="hover:text-rose-500 font-bold leading-none">×</button>
          </span>
        </div>
        <div class="flex gap-1.5">
          <input
            v-model="tagInput"
            type="text"
            @keydown.enter.prevent="addTag()"
            :placeholder="locale === 'zh' ? '输入标签名后回车添加...' : 'Type tag and press Enter...'"
            class="flex-1 rounded-xl bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-text)] px-3 py-1.5 text-xs outline-none focus:border-violet-500"
          />
          <button
            type="button"
            @click="addTag()"
            :disabled="!tagInput.trim()"
            class="px-3 py-1.5 rounded-xl text-xs border border-[var(--tg-border)] bg-[var(--tg-subtle)] text-[var(--tg-text)] hover:border-violet-600 disabled:opacity-40"
          >
            {{ locale === 'zh' ? '添加' : 'Add' }}
          </button>
        </div>
        <div class="flex flex-wrap gap-1.5">
          <button
            v-for="preset in quickTagPresets"
            :key="preset"
            type="button"
            @click="addTag(preset)"
            class="px-2 py-0.5 rounded-full text-[11px] bg-[var(--tg-subtle)] border border-[var(--tg-border)] text-[var(--tg-muted)] hover:text-violet-600 hover:border-violet-600/50 transition-colors"
          >
            + {{ preset }}
          </button>
        </div>
      </div>
    </div>

    <template #footer>
      <div class="flex-1">
        <button 
          @click="$emit('relogin', account?.name)"
          class="px-3.5 py-2 rounded-xl text-sm text-rose-600 dark:text-rose-400 hover:bg-rose-500/10 transition-colors border border-rose-500/30"
        >
          {{ t('editAccount.relogin') }}
        </button>
      </div>
      <button 
        @click="$emit('close')"
        class="px-4 py-2 rounded-xl text-sm text-[var(--tg-muted)] hover:text-[var(--tg-text)] hover:bg-[var(--tg-subtle)] transition-colors"
      >
        {{ t('editAccount.cancel') }}
      </button>
      <button 
        @click="handleSave"
        :disabled="loading"
        class="px-4 py-2 rounded-xl text-sm font-medium tg-accent-btn disabled:opacity-50"
      >
        {{ loading ? t('editAccount.saving') : t('editAccount.saveChanges') }}
      </button>
    </template>
  </Modal>
</template>
