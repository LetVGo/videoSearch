export const CATEGORY_OPTIONS = [
  { value: '', label: '全部赛道' },
  { value: 'ecommerce_product', label: '实物电商好物' },
  { value: 'finance_microloan', label: '金融微贷防坑' },
  { value: 'short_drama', label: '短剧高光投流' },
  { value: 'ai_knowledge_tool', label: 'AI 工具口播' },
  { value: 'playable_game', label: '买量试玩手游' },
  { value: 'general_viral', label: '泛娱乐爆款' },
] as const

export const CATEGORY_LABEL_MAP: Record<string, string> = {
  ecommerce_product: '实物电商好物',
  finance_microloan: '金融微贷防坑',
  short_drama: '短剧高光投流',
  ai_knowledge_tool: 'AI 工具口播',
  playable_game: '买量试玩手游',
  general_viral: '泛娱乐爆款',
}

export const PLATFORM_LABEL_MAP: Record<string, string> = {
  bilibili: 'B站',
  youtube: 'YouTube',
  xiaohongshu: '小红书',
  douyin: '抖音',
  tiktok: 'TikTok',
  meta_ads: 'Meta Ads',
  meta_ad_library: 'Meta Ads',
  tiktok_ads: 'TikTok Ads',
  tiktok_topads: 'TikTok Ads',
}

export const PROVENANCE_LABEL_MAP: Record<string, string> = {
  official_site_orig: '品牌官网母版原图',
  shopify_json_orig: 'Shopify 无损母版原图',
  amazon_1688_clean: '电商平台高清原图',
  app_store_orig: 'App Store 官方原图',
  video_lossless_frame: '视频无损实物原帧',
  ffmpeg_extracted: '视频关键帧原图',
}

export const SLOT_LABEL_MAP: Record<string, string> = {
  front: '正视原图 (Front)',
  side: '侧视原图 (Side)',
  back_or_detail: '背视/细节原图 (Back)',
  real_shot: '场景实拍原图',
  icon: '1024px 官方图标',
  ui_screen: 'App 内部界面原图',
  keyframe: '关键帧',
}

export function formatCompactNumber(num: number | null | undefined): string {
  if (num === null || num === undefined) return '-'
  if (num >= 100_000_000) return `${(num / 100_000_000).toFixed(1)}亿`
  if (num >= 10_000) return `${(num / 10_000).toFixed(1)}万`
  return num.toLocaleString()
}
