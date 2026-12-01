// Keeps every player's grass and shadows at a floor, so nobody turns grass off
// to spot people lying in it. Turned off with "minGraphics": false in
// protection.json. The server tells each player's game when they join; their
// game then checks every few seconds and puts anything below the floor back up,
// saying so once.
class OYB_MinimumGraphics
{
	protected static const int CHECK_MS = 5000;
	protected static const int GRASS_DISTANCE = 150;
	protected static const int GRASS_LOD = 2;
	protected static const int DISTANT_SHADOWS = 1;

	protected static ref OYB_MinimumGraphics s_Instance;

	protected bool m_bTold;

	static OYB_MinimumGraphics Get()
	{
		if (!s_Instance)
			s_Instance = new OYB_MinimumGraphics();

		return s_Instance;
	}

	void Start(bool on)
	{
		ScriptCallQueue queue = GetGame().GetCallqueue();
		queue.Remove(Check);
		if (!on)
			return;

		Check();
		queue.CallLater(Check, CHECK_MS, true);
	}

	protected void Check()
	{
		bool raised;

		int grass = Math.Min(GRASS_DISTANCE, GetGame().GetMaximumGrassDistance());
		if (GetGame().GetGrassDistance() < grass)
		{
			GetGame().SetGrassDistance(grass);
			raised = true;
		}

		bool engineChanged;
		BaseContainer grassSettings = GetGame().GetEngineUserSettings().GetModule("GrassMaterialSettings");
		int lod;
		if (grassSettings && grassSettings.Get("Lod", lod) && lod < GRASS_LOD)
		{
			grassSettings.Set("Lod", GRASS_LOD);
			engineChanged = true;
		}

		BaseContainer video = GetGame().GetEngineUserSettings().GetModule("VideoUserSettings");
		int shadows;
		if (video && video.Get("DistantShadowsQuality", shadows) && shadows < DISTANT_SHADOWS)
		{
			video.Set("DistantShadowsQuality", DISTANT_SHADOWS);
			engineChanged = true;
		}

		if (engineChanged)
		{
			GetGame().UserSettingsChanged();
			raised = true;
		}

		if (raised && !m_bTold)
		{
			m_bTold = true;
			SCR_HintManagerComponent.ShowCustomHint("This server keeps grass and shadows at a minimum so everyone sees the same cover. Yours were raised to it.", "Graphics", 10);
		}
	}
}

modded class SCR_PlayerController
{
	void OYB_SendMinGraphics(bool on)
	{
		if (GetGame().GetPlayerController() == this)
			OYB_RpcDo_MinGraphics(on);
		else
			Rpc(OYB_RpcDo_MinGraphics, on);
	}

	[RplRpc(RplChannel.Reliable, RplRcver.Owner)]
	protected void OYB_RpcDo_MinGraphics(bool on)
	{
		OYB_MinimumGraphics.Get().Start(on);
	}
}

modded class SCR_BaseGameMode
{
	override void OnPlayerConnected(int playerId)
	{
		super.OnPlayerConnected(playerId);

		if (Replication.IsServer())
			GetGame().GetCallqueue().CallLater(OYB_GraphicsConnected, 3000, false, playerId);
	}

	protected void OYB_GraphicsConnected(int playerId)
	{
		SCR_PlayerController controller = SCR_PlayerController.Cast(GetGame().GetPlayerManager().GetPlayerController(playerId));
		if (controller)
			controller.OYB_SendMinGraphics(OYB_BaseProtection.Get().MinGraphics());
	}
}
