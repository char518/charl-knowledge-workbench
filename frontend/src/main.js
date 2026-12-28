import { createApp } from 'vue'
import App from './App.vue'
import router from './router.js'
import { initTheme } from './lib/theme.js'
import './styles.css'

initTheme()
createApp(App).use(router).mount('#app')
