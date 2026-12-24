import { createRouter, createWebHistory } from 'vue-router'
import { ensureAuthLoaded } from './lib/auth.js'
import Login from './views/Login.vue'
import PortalLayout from './layouts/PortalLayout.vue'
import AdminLayout from './layouts/AdminLayout.vue'

// 路由级懒加载：员工端不再下载管理后台代码（R-23）
const EmployeeChat = () => import('./views/EmployeeChat.vue')
const Dashboard = () => import('./views/Dashboard.vue')
const Upload = () => import('./views/Upload.vue')
const Documents = () => import('./views/Documents.vue')
const Chunks = () => import('./views/Chunks.vue')
const Retrieval = () => import('./views/Retrieval.vue')
const KnowledgeBases = () => import('./views/admin/KnowledgeBases.vue')
const DataSources = () => import('./views/admin/DataSources.vue')
const Logs = () => import('./views/admin/Logs.vue')
const Users = () => import('./views/admin/Users.vue')
const ModelConfig = () => import('./views/admin/ModelConfig.vue')
const RecallTests = () => import('./views/admin/RecallTests.vue')
const ApiKeys = () => import('./views/admin/ApiKeys.vue')
const ImBots = () => import('./views/admin/ImBots.vue')
const Branding = () => import('./views/admin/Branding.vue')

const routes = [
  { path: '/login', component: Login, meta: { public: true } },
  { path: '/', redirect: '/chat' },
  {
    path: '/chat', component: PortalLayout, meta: { requiresAuth: true },
    children: [
      { path: '', component: EmployeeChat },
      { path: ':sessionId', component: EmployeeChat }
    ]
  },
  {
    path: '/admin', component: AdminLayout, meta: { requiresAuth: true, requiresAdmin: true },
    children: [
      { path: '', redirect: '/admin/dashboard' },
      { path: 'dashboard', component: Dashboard },
      { path: 'kbs', component: KnowledgeBases },
      { path: 'sources', component: DataSources },
      { path: 'upload', component: Upload },
      { path: 'documents', component: Documents },
      { path: 'chunks/:docId?', component: Chunks },
      { path: 'retrieval/:docId?', component: Retrieval },
      { path: 'recall-tests', component: RecallTests },
      { path: 'api-keys', component: ApiKeys },
      { path: 'im-bots', component: ImBots },
      { path: 'branding', component: Branding },
      { path: 'logs', component: Logs },
      { path: 'users', component: Users },
      { path: 'model-config', component: ModelConfig }
    ]
  },
  { path: '/:pathMatch(.*)*', redirect: '/' }
]

const router = createRouter({
  history: createWebHistory(),
  routes,
  // 切换页面时回到顶部（P2：从长列表切到 Chunk 管理时不再停留在旧滚动位置）
  scrollBehavior: (to, from, savedPosition) => savedPosition || { top: 0 }
})

router.beforeEach(async (to) => {
  const user = await ensureAuthLoaded()
  if (to.meta.public) {
    if (user) return user.role === 'admin' ? '/admin/dashboard' : '/chat'
    return true
  }
  if (to.matched.some(r => r.meta.requiresAuth) && !user) {
    return { path: '/login', query: { redirect: to.fullPath } }
  }
  if (to.matched.some(r => r.meta.requiresAdmin) && user?.role !== 'admin') {
    return '/chat'
  }
  return true
})

export default router
