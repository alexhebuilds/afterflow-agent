import { createRouter, createWebHistory } from 'vue-router'
import Home from '../live/Home.vue'
import { usePortal } from '../live/store'

export const router = createRouter({
  history: createWebHistory(),
  scrollBehavior: () => ({ top: 0 }),
  routes: [
    {
      path: '/',
      name: 'buyer',
      component: Home,
      meta: { title: '服务首页' },
    },
    {
      path: '/buyer',
      redirect: '/',
    },
    {
      path: '/ai-support',
      redirect: '/',
    },
    {
      path: '/agent',
      name: 'agent',
      component: () => import('../live/Workbench.vue'),
      meta: { seller: true, title: '服务处理' },
    },
    {
      path: '/operations',
      name: 'operations',
      component: () => import('../live/Operations.vue'),
      meta: { seller: true, title: '知识与分析' },
    },
    {
      path: '/operations/runs/:run_id',
      name: 'run-archive',
      component: () => import('../live/RunArchive.vue'),
      meta: { seller: true, title: '运行归档' },
    },
    { path: '/login', component: () => import('../live/Login.vue'), meta: { title: '登录' } },
    {
      path: '/legal/privacy',
      name: 'privacy',
      component: () => import('../live/Legal.vue'),
      meta: { title: '隐私说明' },
    },
    {
      path: '/legal/terms',
      name: 'terms',
      component: () => import('../live/Legal.vue'),
      meta: { title: '服务条款' },
    },
    { path: '/support/start', component: Home, meta: { title: '开始服务' } },
    { path: '/support/services', component: Home, meta: { title: '我的服务' } },
    {
      path: '/support/services/:ref',
      component: () => import('../live/ServicePage.vue'),
      meta: { title: '服务详情' },
    },
    { path: '/support/service-status', redirect: '/support/services' },
    {
      path: '/support/search',
      component: () => import('../live/Resources.vue'),
      meta: { title: '资料搜索' },
    },
    {
      path: '/support/manuals',
      component: () => import('../live/Resources.vue'),
      meta: { title: '说明书' },
    },
    {
      path: '/support/products',
      component: () => import('../live/Resources.vue'),
      meta: { title: '产品支持' },
    },
    {
      path: '/support/products/:product_id',
      name: 'product',
      component: () => import('../live/Resources.vue'),
      meta: { title: '产品支持' },
    },
    {
      path: '/support/orders',
      component: () => import('../live/Resources.vue'),
      meta: { title: '订单与质保' },
    },
    {
      path: '/support/contact',
      component: () => import('../live/Resources.vue'),
      meta: { title: '联系支持' },
    },
    {
      path: '/support',
      redirect: '/support/search',
    },
    {
      path: '/:pathMatch(.*)*',
      redirect: '/',
    },
  ],
})

router.beforeEach(async to => {
  const portal = usePortal()
  await portal.boot()
  if (to.meta.seller && portal.ready && portal.identity?.role !== 'seller') {
    return { path: '/login', query: { redirect: to.fullPath, staff: '1' } }
  }
})

router.afterEach(to => {
  document.title = `迹序 TraceWeave · ${String(to.meta.title || 'AI Support')}`
})
