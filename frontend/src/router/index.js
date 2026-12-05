import { createRouter, createWebHashHistory, createWebHistory } from 'vue-router'
import { useHashHistory } from '../demo/demoConfig'
import { routes } from './routes'

const baseUrl = import.meta.env?.BASE_URL || '/'
const history = useHashHistory(import.meta.env)
  ? createWebHashHistory(baseUrl)
  : createWebHistory(baseUrl)

const router = createRouter({
  history,
  routes
})

export default router
