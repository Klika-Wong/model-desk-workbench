import {useCallback, useEffect, useState} from 'react'
import {PanelRightClose, PanelRightOpen} from 'lucide-react'
import {readLocal, saveLocal} from '../api/client'
import {useWorkbench} from '../store'
import type {Activity} from '../components/PendingPermissions'
import RoomPage from './RoomPage'

type Props = {
  feed: Activity[]
  obscured: boolean
  navigate: (page: number) => void
  bindChat: (slot: HTMLDivElement | null) => void
}

export default function RoomDesk({feed, obscured, navigate, bindChat}: Props) {
  const {data, switching, selectProject} = useWorkbench()
  const current = data?.active_project.path
  const [preview, setPreview] = useState('')
  const [conversation, setConversation] = useState('')
  const [team, setTeam] = useState<HTMLDivElement | null>(null)
  const [narrow, setNarrow] = useState(() => matchMedia('(max-width:930px)').matches)
  const [closed, setClosed] = useState(() => narrow || readLocal('project-dock-closed',false))
  const chat = !!current && conversation === current && (!preview || preview === current)
  const showTeam = useCallback(() => { setConversation(''); setClosed(false) }, [])
  useEffect(() => {
    const query = matchMedia('(max-width:930px)')
    const resize = () => setNarrow(query.matches)
    query.addEventListener('change',resize)
    return () => query.removeEventListener('change',resize)
  }, [])
  useEffect(() => {
    if (conversation && (current !== conversation || (preview && preview !== conversation))) setConversation('')
  }, [current, preview, conversation])
  function fold(value: boolean) {
    setClosed(value)
    if (!narrow) saveLocal('project-dock-closed',value)
  }
  async function openChat() {
    if (!current || switching) return
    const target = preview || current
    if (target !== current && !await selectProject({path:target})) return
    setConversation(target)
    fold(false)
    requestAnimationFrame(() => document.querySelector<HTMLTextAreaElement>('#project-chat textarea')?.focus())
  }
  return <div className="work-split room-split" data-compact={closed}>
    <div className="room-main">
      <RoomPage dock={team} reveal={showTeam} preview={setPreview} feed={feed}
        navigate={navigate} openChat={openChat} obscured={obscured}/>
    </div>
    {narrow && !closed && <button className="chat-backdrop" aria-label="收起聊天" onClick={() => fold(true)}/>}
    <aside className="project-dock" aria-label="项目消息">
      <div className="dock-tabs">
        <button id="project-chat-toggle" aria-controls="room-conversation" aria-pressed={chat}
          onClick={openChat} disabled={!current || switching}>项目对话</button>
        <button aria-controls="team-slot" aria-pressed={!chat} disabled={switching} onClick={showTeam}>群聊</button>
        <button className="dock-fold" aria-label={closed?'展开聊天':'收起聊天'} aria-expanded={!closed}
          onClick={() => fold(!closed)}>{closed?<PanelRightOpen size={16}/>:<PanelRightClose size={16}/>}</button>
      </div>
      <div className="dock-slot" id="room-conversation" hidden={!chat || closed} inert={switching}
        ref={chat && !closed ? bindChat : null}>
        {chat && <strong className="room-chat-target" title={current}>{data?.active_project.name}</strong>}
      </div>
      <div className="dock-slot" id="team-slot" hidden={chat || closed} inert={switching} ref={setTeam}/>
      <small className="dock-cost">浏览 0 Token <span>· 发送、派发或复核可能计费</span></small>
    </aside>
  </div>
}
