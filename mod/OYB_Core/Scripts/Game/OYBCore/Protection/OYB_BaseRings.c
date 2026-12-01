// Base protection rings for admins and Game Masters. OYB_ToggleBaseRings (F3,
// rebindable under Settings > Keybinds > OYB) shows or hides each main base's
// zone in the world, in the side's colour: a fence on the outer edge, where the
// warning starts, and a ring further in where enemies get killed. Only drawn on
// the admin's own screen; the server checks the role before sending the zones.
class OYB_BaseRings
{
	protected static const string ACTION = "OYB_ToggleBaseRings";
	protected static const float STEP = 5;
	protected static const int CHUNK = 32;
	protected static const int POST_EVERY = 4;
	protected static const float LINE_HEIGHT = 1.5;
	protected static const float POST_HEIGHT = 12;
	protected static const int REFRESH_MS = 30000;

	protected static ref OYB_BaseRings s_Instance;

	protected bool m_bListening;
	protected bool m_bOn;
	protected string m_sZones;
	protected ref array<ref Shape> m_aShapes = {};

	static OYB_BaseRings Get()
	{
		if (!s_Instance)
			s_Instance = new OYB_BaseRings();

		return s_Instance;
	}

	void Listen()
	{
		if (m_bListening)
			return;

		GetGame().GetInputManager().AddActionListener(ACTION, EActionTrigger.DOWN, Toggle);
		m_bListening = true;
	}

	protected void Toggle()
	{
		if (m_bOn)
		{
			Hide();
			SCR_HintManagerComponent.ShowCustomHint("Base rings hidden", "Base protection", 2);
			return;
		}

		m_bOn = true;
		Request();
		GetGame().GetCallqueue().CallLater(Request, REFRESH_MS, true);
	}

	protected void Hide()
	{
		m_bOn = false;
		m_sZones = string.Empty;
		m_aShapes.Clear();
		GetGame().GetCallqueue().Remove(Request);
	}

	protected void Request()
	{
		SCR_PlayerController controller = SCR_PlayerController.Cast(GetGame().GetPlayerController());
		if (controller)
			controller.OYB_RequestBaseRings();
	}

	void Received(bool allowed, string zones, float warnBand)
	{
		if (!m_bOn)
			return;

		if (!allowed)
		{
			Hide();
			SCR_HintManagerComponent.ShowCustomHint("Only admins and Game Masters can see the base rings.", "Base protection", 4);
			return;
		}

		if (zones.IsEmpty())
		{
			Hide();
			SCR_HintManagerComponent.ShowCustomHint("No main bases found, or base protection is off.", "Base protection", 4);
			return;
		}

		bool first = m_sZones.IsEmpty();
		if (zones == m_sZones)
			return;

		m_sZones = zones;
		Draw(zones, warnBand);
		if (first)
			SCR_HintManagerComponent.ShowCustomHint("Base rings shown. Outer fence: warning starts. Inner ring: enemies get killed.", "Base protection", 5);
	}

	protected void Draw(string zones, float warnBand)
	{
		m_aShapes.Clear();

		array<string> list = {};
		zones.Split("|", list, true);
		foreach (string zone : list)
		{
			array<string> f = {};
			zone.Split(" ", f, true);
			if (f.Count() < 4)
				continue;

			int colour = Color.WHITE;
			FactionManager factions = GetGame().GetFactionManager();
			if (factions)
			{
				Faction faction = factions.GetFactionByKey(f[0]);
				if (faction)
					colour = faction.GetFactionColor().PackToInt();
			}

			vector centre = Vector(f[1].ToFloat(), 0, f[2].ToFloat());
			float radius = f[3].ToFloat();
			Ring(centre, radius, colour, true);
			if (radius - warnBand > 0)
				Ring(centre, radius - warnBand, colour, false);
		}
	}

	// A circle following the ground, in chunks (CreateLines takes a fixed-size
	// array), with upright posts every few points when `posts` is set.
	protected void Ring(vector centre, float radius, int colour, bool posts)
	{
		BaseWorld world = GetGame().GetWorld();
		int count = Math.Max(CHUNK, Math.Round(Math.PI2 * radius / STEP / CHUNK) * CHUNK);
		ShapeFlags flags = ShapeFlags.VISIBLE | ShapeFlags.NOOUTLINE;

		vector pts[33];
		vector post[2];
		for (int start = 0; start < count; start += CHUNK)
		{
			for (int k = 0; k <= CHUNK; k++)
			{
				int i = start + k;
				float angle = Math.PI2 * i / count;
				float x = centre[0] + Math.Cos(angle) * radius;
				float z = centre[2] + Math.Sin(angle) * radius;
				float y = world.GetSurfaceY(x, z);
				pts[k] = Vector(x, y + LINE_HEIGHT, z);

				if (posts && k < CHUNK && i % POST_EVERY == 0)
				{
					post[0] = Vector(x, y, z);
					post[1] = Vector(x, y + POST_HEIGHT, z);
					m_aShapes.Insert(Shape.CreateLines(colour, flags, post, 2));
				}
			}

			m_aShapes.Insert(Shape.CreateLines(colour, flags, pts, CHUNK + 1));
		}
	}
}

modded class SCR_PlayerController
{
	override void OnControlledEntityChanged(IEntity from, IEntity to)
	{
		super.OnControlledEntityChanged(from, to);

		if (GetGame().GetPlayerController() == this)
			OYB_BaseRings.Get().Listen();
	}

	void OYB_RequestBaseRings()
	{
		if (Replication.IsServer())
			OYB_RpcAsk_BaseRings();
		else
			Rpc(OYB_RpcAsk_BaseRings);
	}

	[RplRpc(RplChannel.Reliable, RplRcver.Server)]
	protected void OYB_RpcAsk_BaseRings()
	{
		OYB_BaseProtection protection = OYB_BaseProtection.Get();
		bool allowed = protection.CanSeeRings(GetPlayerId());
		string zones;
		if (allowed)
			zones = protection.ZonesText();

		if (GetGame().GetPlayerController() == this)
			OYB_RpcDo_BaseRings(allowed, zones, protection.WarnBand());
		else
			Rpc(OYB_RpcDo_BaseRings, allowed, zones, protection.WarnBand());
	}

	[RplRpc(RplChannel.Reliable, RplRcver.Owner)]
	protected void OYB_RpcDo_BaseRings(bool allowed, string zones, float warnBand)
	{
		OYB_BaseRings.Get().Received(allowed, zones, warnBand);
	}
}
