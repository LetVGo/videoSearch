export interface LibraryStats {
  total_videos: number
  total_entities: number
  by_category: Record<string, number>
  by_tier: Record<'S' | 'A' | 'B' | 'C', number>
}

export interface VideoEntityBrief {
  id: number
  kind: string
  name: string
  brand: string | null
  pack_mode: string
}

export interface VideoSummary {
  id: number
  platform: string
  title: string
  source_url: string
  traffic_type: string
  vertical_category: string
  sub_category: string | null
  duration_sec: number | null
  ai_disclosure: string
  cuts_first_3s: number | null
  avg_shot_len_sec: number | null
  views: number | null
  likes: number | null
  favorites: number | null
  active_ad_days: number | null
  has_local_video: boolean
  viral_tier: 'S' | 'A' | 'B' | 'C'
  viral_score: number
  viral_formula: string | null
  hook_type: string | null
  thumb_media_url: string | null
  entity: VideoEntityBrief | null
}

export interface OriginalAssetItem {
  id: number
  asset_type: string
  asset_slot: string
  provenance: string
  width_px: number | null
  height_px: number | null
  byte_size: number
  verified: boolean
  verify_error: string | null
  audit_status: string
  audit_reason: string | null
  detected_angle: string | null
  timestamp_sec: number | null
  note: string | null
  media_url: string | null
  original_source_url: string | null
}

export interface VideoSegmentItem {
  seq: number
  start_sec: number
  end_sec: number
  role: string
  visual_description: string
  dialogue_or_caption: string | null
}

export interface SiblingHookItem {
  id: number
  platform: string
  title: string
  viral_tier: string
  viral_score: number
  hook_type: string | null
  hook_first_3s_desc: string | null
}

export interface PromotedEntityDetail {
  id: number
  entity_key: string
  entity_kind: string
  canonical_name: string
  brand_or_developer: string | null
  model_or_bundle_id: string | null
  seller_price_display: string | null
  official_site_url: string | null
  primary_store_url: string | null
  asset_pack_mode: string
  match_level: string
  grounding_confidence: number
  evidence_chain: string[]
  assets: OriginalAssetItem[]
  sibling_viral_hooks: SiblingHookItem[]
}

export interface VideoDetail {
  id: number
  dedup_key: string
  platform: string
  title: string
  description: string | null
  source_url: string
  video_stream_url: string | null
  traffic_type: string
  vertical_category: string
  sub_category: string | null
  duration_sec: number | null
  resolution: string | null
  ai_disclosure: string
  pacing: {
    cuts_first_3s: number | null
    avg_shot_len_sec: number | null
    opening_audio_peak_db: number | null
    bgm_title: string | null
    speech_wpm: number | null
  }
  metrics: {
    views: number | null
    likes: number | null
    favorites: number | null
    comments: number | null
    shares: number | null
    impressions_range: string | null
    active_ad_days: number | null
    disclosed_cvr: number | null
    platform_cvr_tier: string | null
  }
  creator: {
    name: string
    profile_url: string | null
    bio_official_site_url: string | null
    follower_count: number | null
  } | null
  viral: {
    track: string
    tier: 'S' | 'A' | 'B' | 'C'
    score: number
    breakout_ratio: number | null
    reasons: string[]
  } | null
  analysis: {
    summary_overview: string
    hook_type: string
    hook_first_3s_desc: string
    creative_format: string
    value_proposition: string
    proof_mechanism: string
    audience_motivation: string
    viral_formula: string
    compliance_flags: string[]
    extracted_qr_urls: string[]
    extracted_search_passcodes: string[]
    transcript_full_text: string | null
    ocr_highlights_text: string | null
    model_name: string
  } | null
  segments: VideoSegmentItem[]
  entity: PromotedEntityDetail | null
  video_assets: OriginalAssetItem[]
}

export interface TableThumbItem {
  slot: string
  res: string
  url: string
  raw_url: string
  note: string
}

export interface TableSegmentBrief {
  start_sec: number
  end_sec: number
  role: string
  text: string
}

export interface TableVideoRow {
  id: number
  platform: string
  category: string
  traffic_type: string
  tier: 'S' | 'A' | 'B' | 'C'
  score: number
  title: string
  source_url: string
  video_stream_url: string | null
  poster_url: string | null
  duration_sec: number | null
  avg_shot_len_sec: number | null
  ai_disclosure: string
  views: number | null
  likes: number | null
  favorites: number | null
  active_ad_days: number | null
  impressions_range: string | null
  viral_formula: string | null
  segment_items: TableSegmentBrief[]
  entity_name: string | null
  entity_kind: string | null
  entity_brand: string | null
  entity_url: string | null
  thumbs: TableThumbItem[]
}

export interface JobSseEvent {
  event: string
  stage?: string
  message: string
  timestamp?: string
  discovered_count?: number
  viral_passed_count?: number
  harvested_video_ids?: number[]
}

export interface CollectionJobDto {
  id: string
  query_prompt: string
  status: string
  progress_stage: string
  discovered_count: number
  viral_passed_count: number
  error_message: string | null
  started_at: string
  finished_at: string | null
  events?: JobSseEvent[]
}

export interface ConnectorsRuntimeStatus {
  split_tunnel_proxy: boolean
  ytdlp_ready: boolean
  ffmpeg_ready: boolean
  playwright_browser_channel: string | null
  opencli_installed: boolean
  opencli_bridge_online: boolean
  youtube_data_api_configured: boolean
  douyin_api_configured: boolean
  domain_circuit_open: Record<string, boolean>
  channels: Record<string, string>
}

export interface AssetHealthReport {
  ok: boolean
  total_videos?: number
  valid_video_files?: number
  total_assets: number
  valid_assets: number
  healed_assets: number
  broken_assets: number
  complete_3view_entities: number
  total_physical_entities: number
  issues: string[]
}

export interface WatchRadarItem {
  video_id: number
  title: string
  platform: string
  refreshed_live: boolean
  snapshots_count: number
  views_before: number
  views_now: number
  delta_views: number
  delta_weighted_engagement: number
  views_per_hour_slope: number
  ew_per_hour_slope: number
  viral_tier: string
  viral_score: number
}

export interface InsightsReport {
  scope: string
  category: string | null
  job_id: string | null
  total_videos: number
  tier_counts: Record<string, number>
  category_counts: Record<string, number>
  traffic_counts: Record<string, number>
  pacing_benchmarks: {
    median_duration_sec: number | null
    avg_cuts_first_3s: number | null
    median_asl_sec: number | null
    median_speech_wpm: number | null
    avg_opening_peak_db: number | null
  }
  top_hook_types: Array<{ hook_type: string; count: number }>
  top_hooks: Array<{
    video_id?: number
    tier: string
    score: number
    title: string
    platform: string
    speech_wpm?: number | null
    hook_first_3s_desc?: string | null
    viral_formula?: string | null
  }>
  entity_clusters: Array<{
    entity_id: number
    name: string
    kind: string
    brand: string | null
    url: string | null
    approved_assets: number
    video_count: number
    max_score: number
    hook_variants: Array<{
      video_id: number
      tier: string
      score: number
      title: string
      hook_desc: string | null
    }>
  }>
  compliance_summary: Array<{ flag: string; count: number }>
  report_markdown: string
  saved_report_path: string
}
