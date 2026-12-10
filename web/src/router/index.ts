import { createRouter, createWebHistory } from 'vue-router'
import InspirationPlazaView from '@/views/InspirationPlazaView.vue'
import MultiSheetTableView from '@/views/MultiSheetTableView.vue'
import InsightsReportView from '@/views/InsightsReportView.vue'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    {
      path: '/',
      name: 'plaza',
      component: InspirationPlazaView,
    },
    {
      path: '/table',
      name: 'table',
      component: MultiSheetTableView,
    },
    {
      path: '/insights',
      name: 'insights',
      component: InsightsReportView,
    },
  ],
})

export default router
