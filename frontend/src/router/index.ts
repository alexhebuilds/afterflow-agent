import { createRouter, createWebHistory } from 'vue-router'
import Home from '../live/Home.vue'
import { usePortal } from '../live/store'

export const router = createRouter({
  history: createWebHistory(),
  routes: [
    {
      path: '/prototype',
      component: () => import('../prototype/PrototypeShell.vue'),
      meta: { prototype: true },
      children: [
        { path: '', component: () => import('../prototype/pages/BuyerHome.vue') },
        { path: 'products', component: () => import('../prototype/pages/ProductCatalog.vue') },
        { path: 'products/:product_id', component: () => import('../prototype/pages/ProductDetail.vue') },
        { path: 'search', component: () => import('../prototype/pages/SearchPage.vue') },
        { path: 'services', component: () => import('../prototype/pages/ServicesList.vue') },
        { path: 'services/:ref', component: () => import('../prototype/pages/ServiceDetail.vue') },
        { path: 'orders', component: () => import('../prototype/pages/OrdersPage.vue') },
        { path: 'contact', component: () => import('../prototype/pages/ContactPage.vue') },
        { path: 'account', component: () => import('../prototype/pages/AccountPage.vue') },
        { path: 'login', component: () => import('../prototype/pages/LoginPage.vue') },
        { path: 'staff/services', component: () => import('../prototype/pages/StaffWorkbench.vue') },
        { path: 'staff/knowledge', component: () => import('../prototype/pages/KnowledgeManagement.vue') },
        { path: 'staff/products', component: () => import('../prototype/pages/ProductManagement.vue') },
        { path: 'staff/analytics', component: () => import('../prototype/pages/AnalyticsPage.vue') },
        { path: 'guide', component: () => import('../prototype/pages/PrototypeGuide.vue') },
      ],
    },
    {
      path: '/',
      name: 'buyer',
      component: Home,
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
      meta: { seller: true },
    },
    {
      path: '/operations',
      name: 'operations',
      component: () => import('../live/Operations.vue'),
      meta: { seller: true },
    },
    { path: '/login', component: () => import('../live/Login.vue') },
    { path: '/support/services', component: Home },
    { path: '/support/services/:ref', component: () => import('../live/ServicePage.vue') },
    { path: '/support/service-status', redirect: '/support/services' },
    ...['search', 'products', 'products/:product_id', 'manuals', 'orders', 'contact'].map(path => ({
      path: `/support/${path}`,
      component: () => import('../live/Resources.vue'),
    })),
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
  if (to.matched.some(record => record.meta.prototype)) return
  const portal = usePortal()
  await portal.boot()
  if (to.meta.seller && portal.ready && portal.identity?.role !== 'seller') {
    return { path: '/login', query: { redirect: to.path, staff: '1' } }
  }
})

router.afterEach(to => {
  if (to.path.startsWith('/prototype')) {
    document.title = `迹序 TraceWeave · 交互原型`
    return
  }
  const domain = to.path.startsWith('/agent') || to.path.startsWith('/operations') ? '卖家工作台' : 'AI Support'
  document.title = `迹序 TraceWeave · ${domain}`
})
