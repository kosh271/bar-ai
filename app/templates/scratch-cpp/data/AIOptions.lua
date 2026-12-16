--
-- Custom Options Definition Table format
--

local options = {
	{ -- bool
		key     = 'game_config',
		name    = 'Load game config',
		desc    = 'Enable loading of game-side config',
		type    = 'bool',
		def     = false,
	},
	{ -- list
		key     = 'profile',
		name    = 'Profile',
		desc    = 'AI profile name.\nkey: profile',
		type    = 'list',
		def     = 'default',
		items   = {
			{
				key  = 'default',
				name = 'Default',
				desc = 'Default',
			},
		},
	},
}

return options
