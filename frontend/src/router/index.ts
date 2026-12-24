import { defineComponent } from 'vue'
import { createRouter, createWebHistory } from 'vue-router'
import Layout from '../views/Layout.vue'
import { clearAuthToken, getAuthToken, isJwtTokenValid } from '../lib/jwt'

// Overlay routes render on top of the always-mounted full-bleed Canvas inside Layout.vue
const CanvasOverlayRouteStub = defineComponent({
  name: 'CanvasOverlayRouteStub',
  render: () => null,
})

const router = createRouter({
  history: createWebHistory(),
  routes: [
    {
      path: '/',
      component: Layout,
      redirect: '/tasks',
      children: [
        { path: 'dashboard', redirect: '/tasks' },
        { path: 'tasks', name: 'tasks', component: CanvasOverlayRouteStub },
        { path: 'accounts', name: 'accounts', component: CanvasOverlayRouteStub },
        { path: 'scripts', redirect: { name: 'tasks', query: { tab: 'scripts' } } },
        { path: 'logs', name: 'logs', component: CanvasOverlayRouteStub },
        { path: 'settings', name: 'settings', component: CanvasOverlayRouteStub },
        { path: 'profile', name: 'profile', component: CanvasOverlayRouteStub },
        { path: 'chat', redirect: '/tasks' },
        { path: 'workflows', redirect: '/tasks' },
      ],
    },
    {
      path: '/login',
      name: 'login',
      component: () => import('../views/Login.vue'),
    },
    {
      path: '/:pathMatch(.*)*',
      name: 'not-found',
      component: () => import('../views/NotFound.vue'),
    },
  ],
})

router.beforeEach((to) => {
  const token = getAuthToken()
  const isValidToken = isJwtTokenValid(token)
  if (token && !isValidToken) {
    clearAuthToken()
  }

  if (to.name === 'login') {
    if (isValidToken) {
      return { name: 'tasks' }
    }
    return
  }

  if (to.name === 'not-found') {
    return
  }

  if (!isValidToken) {
    return { name: 'login' }
  }
})

export default router
