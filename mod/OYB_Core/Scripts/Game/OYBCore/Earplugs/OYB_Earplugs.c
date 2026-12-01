// Earplugs: one key turns game sounds (gunfire, engines, the world) down to a
// quarter and back. Voice chat, radio, music and the menus are left alone. The
// key is OYB_ToggleEarplugs (F2, or Left Bumper + D-pad down on a controller),
// rebindable under Settings > Keybinds > OYB. Purely on the player's own game;
// it never touches their saved volume setting.
class OYB_Earplugs
{
	protected static const string ACTION = "OYB_ToggleEarplugs";
	protected static const float PLUGGED = 0.25;

	protected static ref OYB_Earplugs s_Instance;

	protected bool m_bListening;
	protected bool m_bIn;

	static OYB_Earplugs Get()
	{
		if (!s_Instance)
			s_Instance = new OYB_Earplugs();

		return s_Instance;
	}

	void Listen()
	{
		if (m_bListening)
			return;

		GetGame().GetInputManager().AddActionListener(ACTION, EActionTrigger.DOWN, Toggle);
		m_bListening = true;
	}

	bool IsIn()
	{
		return m_bIn;
	}

	protected void Toggle()
	{
		Set(!m_bIn);
	}

	void Set(bool plugged)
	{
		m_bIn = plugged;
		if (plugged)
			AudioSystem.SetMasterVolume(AudioSystem.SFX, PLUGGED);
		else
			AudioSystem.SetMasterVolume(AudioSystem.SFX, 1);

		string text = "Earplugs out";
		if (plugged)
			text = "Earplugs in";
		SCR_HintManagerComponent.ShowCustomHint(text, "Earplugs", 2);
	}
}

modded class SCR_PlayerController
{
	override void OnControlledEntityChanged(IEntity from, IEntity to)
	{
		super.OnControlledEntityChanged(from, to);

		if (GetGame().GetPlayerController() == this)
			OYB_Earplugs.Get().Listen();
	}
}
