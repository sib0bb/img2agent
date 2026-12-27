import '@fontsource-variable/inter/wght.css'
import './styles/base.css'
import './styles/controls.css'
import './styles/shell.css'
import './styles/studio.css'
import './styles/characters.css'
import './styles/settings.css'
import './styles/image.css'
import './styles/lab.css'
import './styles/gallery.css'
import './api/shell'
import { createRoot } from 'react-dom/client'
import { connectEngine } from './state/connect'
import { App } from './App'

connectEngine()
createRoot(document.getElementById('root')!).render(<App />)
