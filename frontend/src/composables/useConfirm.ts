import { ref } from 'vue'

export interface ConfirmOptions {
  title?: string
  message: string
  confirmText?: string
  cancelText?: string
  danger?: boolean
}

interface ConfirmState extends ConfirmOptions {
  isOpen: boolean
  resolve: ((value: boolean) => void) | null
}

const confirmState = ref<ConfirmState>({
  isOpen: false,
  title: '',
  message: '',
  confirmText: '',
  cancelText: '',
  danger: false,
  resolve: null,
})

export const useConfirm = () => {
  const ask = (options: ConfirmOptions | string): Promise<boolean> => {
    const normalized: ConfirmOptions =
      typeof options === 'string' ? { message: options } : options

    const prevResolver = confirmState.value.resolve
    if (prevResolver) {
      confirmState.value.resolve = null
      prevResolver(false)
    }

    return new Promise((resolve) => {
      confirmState.value = {
        isOpen: true,
        title: normalized.title || '',
        message: normalized.message,
        confirmText: normalized.confirmText || '',
        cancelText: normalized.cancelText || '',
        danger: Boolean(normalized.danger),
        resolve,
      }
    })
  }

  const respond = (accepted: boolean) => {
    const resolver = confirmState.value.resolve
    confirmState.value.isOpen = false
    confirmState.value.resolve = null
    if (resolver) resolver(accepted)
  }

  return {
    confirmState,
    ask,
    respond,
  }
}
